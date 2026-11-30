#!/usr/bin/env bash
# The terminals' shared status board: one append-only file instead of a
# message to every peer (.claude/commands/work.md).
#
# A message to six peers is six interruptions: each lands in the receiver's
# context and usually costs a reply turn. Claims, merged PRs, migration
# numbers and "I'm stopping" go on the board; a peer reads it when it needs
# to (before planning, before pushing to main), with `board.sh new` showing only
# what it has not seen yet. Send a direct message only when one specific
# peer must act (your files overlap theirs, they left something behind).
#
# Usage:
#   scripts/board.sh post <kind> <text>   kind: claim release merged migration stop note
#   scripts/board.sh new                  entries since you last ran `new` (per TERMINAL_NAME)
#   scripts/board.sh show [N]             the last N entries (default 30)
#
# Who you are: $TERMINAL_NAME (e.g. "Hugin (crm-fd)"). The file lives
# under the git common dir, so every worktree sees the same board, and it is
# never committed.
set -uo pipefail

common=$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null) || {
  echo "board: not inside the repository" >&2
  exit 2
}
dir="$common/terminal-locks"
board="$dir/board.log"
mkdir -p "$dir"
touch "$board"
# Who you are: $TERMINAL_NAME, else your worktree's name (one per terminal,
# CLAUDE.md step 3). Claude Code's Bash tool keeps no variables between
# calls, and the user name is the same for every terminal.
me=${TERMINAL_NAME:-$(basename "$(git rev-parse --show-toplevel 2>/dev/null || echo unknown)")}

kinds="claim release merged migration stop note"

append() {
  # A short mkdir mutex: two terminals posting at the same moment must not
  # interleave a line.
  local m="$dir/board.mutex" tries=0
  until mkdir "$m" 2>/dev/null; do
    tries=$((tries + 1))
    if [ "$tries" -gt 50 ]; then rm -rf "$m"; fi # a poster that died holding it
    sleep 0.1
  done
  printf '%s\n' "$1" >> "$board"
  rmdir "$m"
}

case "${1:-show}" in
  post)
    kind=${2:-}
    shift 2 2>/dev/null || true
    text=$*
    case " $kinds " in
      *" $kind "*) ;;
      *) echo "board: kind is one of: $kinds" >&2; exit 2 ;;
    esac
    [ -n "$text" ] || { echo "board: say what (board.sh post $kind <text>)" >&2; exit 2; }
    # One line per entry: newlines in the text would break `show` and `new`.
    text=$(printf '%s' "$text" | tr '\r\n' '  ')
    append "$(date '+%Y-%m-%d %H:%M') | $me | $kind | $text"
    echo "board: posted ($kind)"
    ;;
  new)
    key=$(printf '%s' "$me" | tr -c 'A-Za-z0-9-' '_')
    seen="$dir/board.seen.$key"
    last=$(cat "$seen" 2>/dev/null || echo 0)
    total=$(wc -l < "$board" | tr -d ' ')
    [ "$total" -lt "$last" ] && last=0 # the board was emptied: show it from the top
    if [ "$total" -le "$last" ]; then
      echo "board: nothing new"
    else
      tail -n +"$((last + 1))" "$board"
    fi
    printf '%s' "$total" > "$seen"
    ;;
  show)
    n=${2:-30}
    case "$n" in "" | *[!0-9]*) echo "board: show takes a number" >&2; exit 2 ;; esac
    tail -n "$n" "$board"
    ;;
  *)
    sed -n '2,20p' "$0"
    exit 2
    ;;
esac
