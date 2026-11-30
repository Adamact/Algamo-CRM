#!/usr/bin/env bash
# Named locks shared by every terminal and worktree of this repository.
#
# Several Claude terminals work this repo at once on one machine
# (.claude/commands/work.md). Two shared things can only be used by one of
# them at a time:
#   app    the dev app: the API on :8020, Vite on :5173, and Adam's Chrome
#   db     anything that changes the shared dev database (crm_dev) or Redis:
#          `crm db-migrate` with an unlanded migration, seeding,
#          `docker compose down -v`, FLUSHDB
# Integration tests need neither: every run gets its own databases
# (docs/testing.md).
#
# Usage:
#   scripts/lock.sh take    <name> [note]   take it now, or exit 1 and say who holds it
#   scripts/lock.sh wait    <name> [note]   take it, waiting until it is free
#   scripts/lock.sh release <name>          release it (only its holder may)
#   scripts/lock.sh status  [name]          who holds what, and since when
#
# Who you are: $TERMINAL_NAME (e.g. "Hugin (crm-fd)"), else your worktree's name.
# A lock is a directory under the git common dir, so every worktree sees the
# same one; mkdir is atomic, so two terminals cannot both take it. A lock
# older than its limit (app 90 min, db 30 min, override with
# LOCK_STALE_MINUTES) is treated as abandoned: `wait` and `take` break it and
# say so. Run `wait` with run_in_background; never poll it in a loop.
#
# `wait` is a queue, first come first served: each waiter takes a ticket in
# <name>.queue/, and only the oldest ticket whose waiter is still alive may
# take the lock, so nobody is overtaken again and again. `take` does not
# jump the queue either: it fails while anyone is waiting.
set -uo pipefail

common=$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null) || {
  echo "lock: not inside the repository" >&2
  exit 2
}
dir="$common/terminal-locks"
mkdir -p "$dir"
me=${TERMINAL_NAME:-$(basename "$(git rev-parse --show-toplevel 2>/dev/null || echo unknown)")} # else your worktree's name: one per terminal

# Every terminal runs the same lock protocol: the lock.sh on origin/main, not
# the copy in its own worktree, which may be older (in another repo, a new
# lock.sh polling faster than old copies starved a queue for 45 minutes). The file is named after its
# git blob, so concurrent terminals never write the same file twice.
# LOCK_SH_LOCAL=1 runs this copy (to test a change to lock.sh itself).
if [ -z "${LOCK_SH_LOCAL:-}" ] && [ -z "${LOCK_SH_EXECED:-}" ]; then
  blob=$(git rev-parse -q --verify "origin/main:scripts/lock.sh" 2>/dev/null || true)
  if [ -n "$blob" ] && [ "$blob" != "$(git hash-object "$0" 2>/dev/null)" ]; then
    latest="$dir/lock.sh.$blob"
    if [ ! -s "$latest" ]; then
      git cat-file blob "$blob" > "$latest.$$" 2>/dev/null && mv -f "$latest.$$" "$latest" 2>/dev/null
      rm -f "$latest.$$"
    fi
    if [ -s "$latest" ]; then
      export LOCK_SH_EXECED=1
      exec bash "$latest" "$@"
    fi
  fi
fi

stale_minutes() {
  if [ -n "${LOCK_STALE_MINUTES:-}" ]; then echo "$LOCK_STALE_MINUTES"; return; fi
  case "$1" in
    app) echo 90 ;;
    db) echo 30 ;;
    *) echo 60 ;;
  esac
}

valid_name() {
  case "$1" in
    "" | *[!a-z0-9-]*) echo "lock: a lock name is lowercase letters, digits and '-' (got '$1')" >&2; exit 2 ;;
  esac
}

describe() {
  local d="$dir/$1.lock"
  [ -d "$d" ] || return 1
  local owner since note
  owner=$(cat "$d/owner" 2>/dev/null || echo "?")
  since=$(cat "$d/since" 2>/dev/null || echo 0)
  note=$(cat "$d/note" 2>/dev/null || true)
  local age=$(( ($(date +%s) - since) / 60 ))
  echo "$1: held by $owner for ${age} min${note:+ ($note)}"
}

age_minutes() {
  local since
  since=$(cat "$dir/$1.lock/since" 2>/dev/null || echo 0)
  echo $(( ($(date +%s) - since) / 60 ))
}

try_take() {
  local name=$1 note=$2 d="$dir/$1.lock"
  if mkdir "$d" 2>/dev/null; then
    printf '%s' "$me" > "$d/owner"
    date +%s > "$d/since"
    printf '%s' "$note" > "$d/note"
    echo "lock: $name taken by $me${note:+ ($note)}"
    return 0
  fi
  # Written a moment after mkdir by the holder: treat a lock without them as fresh.
  [ -f "$d/since" ] || return 1
  local age limit
  age=$(age_minutes "$name")
  limit=$(stale_minutes "$name")
  if [ "$age" -ge "$limit" ]; then
    echo "lock: breaking abandoned lock -> $(describe "$name") (limit $limit min)" >&2
    rm -rf "$d"
    try_take "$name" "$note"
    return $?
  fi
  return 1
}

# --- the queue ---------------------------------------------------
# A ticket is a file <name>.queue/<epoch-ns>.<shell pid>; its content is the
# waiter's name and its Git Bash pid. Sorting the names gives the order.

queue_dir() { echo "$dir/$1.queue"; }

# A waiter is alive as long as its lock.sh process is. `kill -0` on the Git
# Bash pid costs nothing, where `tasklist` spawned a process per ticket per
# poll (about 250 ms each). A live waiter keeps its place however long it
# waits; only a ticket without a pid falls back to an age limit.
ticket_dead() {
  local t=$1 pid born
  pid=$(sed -n 2p "$t" 2>/dev/null)
  if [ -n "$pid" ]; then
    ! kill -0 "$pid" 2>/dev/null
    return
  fi
  born=$(basename "$t")
  born=${born%%.*}
  born=${born:0:10}
  [ $(( $(date +%s) - ${born:-0} )) -ge $(( 2 * $(stale_minutes "$2") * 60 )) ]
}

# Drop the tickets of waiters that are gone (killed terminal, Ctrl-C). With
# `head`, only until the first live ticket: that is all a waiter needs.
prune_queue() {
  local q t
  q=$(queue_dir "$1")
  [ -d "$q" ] || return 0
  for t in $(ls "$q" 2>/dev/null | sort); do
    if ticket_dead "$q/$t" "$1"; then
      rm -f "$q/$t"
    elif [ "${2:-}" = head ]; then
      return 0
    fi
  done
}

queue_head() {
  local q
  q=$(queue_dir "$1")
  ls "$q" 2>/dev/null | sort | head -n 1
}

queue_list() {
  local q t
  q=$(queue_dir "$1")
  [ -d "$q" ] || return 0
  for t in $(ls "$q" 2>/dev/null | sort); do
    printf '  waiting: %s\n' "$(sed -n 1p "$q/$t" 2>/dev/null)"
  done
}

cmd=${1:-status}
name=${2:-}
note=${3:-}
case "$cmd" in
  take)
    valid_name "$name"
    prune_queue "$name" head
    if [ -n "$(queue_head "$name")" ]; then
      echo "lock: $name has a queue; use \`wait\` to join it" >&2
      queue_list "$name" >&2
      exit 1
    fi
    if try_take "$name" "$note"; then exit 0; fi
    echo "lock: $(describe "$name")" >&2
    exit 1
    ;;
  wait)
    valid_name "$name"
    q=$(queue_dir "$name")
    mkdir -p "$q"
    ticket="$(date +%s%N).$$"
    printf '%s\n%s\n' "$me" "$$" > "$q/$ticket"
    trap 'rm -f "$q/$ticket"' EXIT
    trap 'exit 130' INT TERM
    said=""
    while :; do
      prune_queue "$name" head
      [ -f "$q/$ticket" ] || printf '%s\n%s\n' "$me" "$$" > "$q/$ticket" # removed by mistake: rejoin
      if [ "$(queue_head "$name")" = "$ticket" ] && try_take "$name" "$note"; then
        rm -f "$q/$ticket"
        break
      fi
      if [ -z "$said" ]; then
        ahead=$(( $(ls "$q" 2>/dev/null | sort | grep -n -x -F "$ticket" | cut -d: -f1) - 1 ))
        echo "lock: waiting, $(describe "$name" || echo "$name: free")${ahead:+; $ahead ahead in the queue}" >&2
        said=1
      fi
      sleep 5
    done
    ;;
  release)
    valid_name "$name"
    d="$dir/$name.lock"
    if [ ! -d "$d" ]; then echo "lock: $name is not held"; exit 0; fi
    owner=$(cat "$d/owner" 2>/dev/null || echo "?")
    if [ "$owner" != "$me" ] && [ -z "${LOCK_FORCE:-}" ]; then
      echo "lock: $name is held by $owner, not $me (LOCK_FORCE=1 to release it anyway)" >&2
      exit 1
    fi
    rm -rf "$d"
    echo "lock: $name released by $me"
    ;;
  status)
    found=""
    for d in "$dir"/*.lock; do
      [ -d "$d" ] || continue
      n=$(basename "$d" .lock)
      if [ -n "$name" ] && [ "$n" != "$name" ]; then continue; fi
      describe "$n"
      prune_queue "$n"
      queue_list "$n"
      found=1
    done
    [ -n "$found" ] || echo "lock: nothing is held${name:+ ($name is free)}"
    ;;
  *)
    sed -n '2,19p' "$0"
    exit 2
    ;;
esac
