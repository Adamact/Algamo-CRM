#!/usr/bin/env bash
# Create the worktree for one issue, so
# a terminal never shares files, a git index or test runs with another one.
#
# Usage:  bash scripts/wt-new.sh <issue-number> <slug>    e.g.  bash scripts/wt-new.sh 52 import-fixtures
#
# Creates ../algamo-crm-<n> next to the main checkout on the branch
# issue/<n>-<slug> from origin/main, or reuses the worktree when it exists.
# A paused issue (scripts/issues.sh) has a pushed branch origin/issue/<n>-*
# (older ones with a draft PR): the worktree then continues that branch, and <slug> is
# ignored.
#
# Then it copies the main checkout's .env (gitignored, so a new worktree has
# none), plus any other untracked local files listed one per line in
# .git/info/worktree-files (machine-local, never committed), and runs
# `uv sync` (the worktree gets its own .venv). The frontend
# needs `npm --prefix frontend ci` the first time; never junction
# node_modules to the main checkout's: `git worktree remove` follows the
# junction and deletes the main copy.
#
# When the issue is closed (step 9):
#   git worktree remove ../algamo-crm-<n> && git branch -D issue/<n>-<slug>
set -euo pipefail

n=${1:-}
slug=${2:-}
case "$n" in
  "" | *[!0-9]*) echo "usage: bash scripts/wt-new.sh <issue-number> <slug>" >&2; exit 2 ;;
esac

common=$(git rev-parse --path-format=absolute --git-common-dir)
main=$(dirname "$common")
path="$(dirname "$main")/algamo-crm-$n"

git -C "$main" fetch -q origin
if [ -d "$path" ]; then
  echo "wt-new: $path exists (branch $(git -C "$path" rev-parse --abbrev-ref HEAD))"
else
  remote=$(git -C "$main" for-each-ref --format='%(refname:strip=3)' "refs/remotes/origin/issue/$n-*")
  if [ "$(printf '%s\n' "$remote" | grep -c .)" -gt 1 ]; then
    echo "wt-new: several pushed branches for #$n; pick one by hand:" >&2
    printf '  origin/%s\n' $remote >&2
    exit 1
  elif [ -n "$remote" ]; then
    branch=$remote
    echo "wt-new: continuing the pushed branch origin/$branch"
    if git -C "$main" show-ref -q --verify "refs/heads/$branch"; then
      git -C "$main" worktree add "$path" "$branch"
    else
      git -C "$main" worktree add --track -b "$branch" "$path" "origin/$branch"
    fi
  else
    case "$slug" in
      "" | *[!a-z0-9-]*) echo "wt-new: give a slug (lowercase letters, digits, '-')" >&2; exit 2 ;;
    esac
    branch="issue/$n-$slug"
    if git -C "$main" show-ref -q --verify "refs/heads/$branch"; then
      git -C "$main" worktree add "$path" "$branch"
    else
      # --no-track: a bare `git push` must never target main; push with
      # `git push -u origin HEAD`.
      git -C "$main" worktree add --no-track -b "$branch" "$path" origin/main
    fi
  fi
fi

if [ -f "$main/.env" ] && [ ! -f "$path/.env" ]; then
  cp "$main/.env" "$path/.env"
  echo "wt-new: copied .env from the main checkout"
fi
extra="$common/info/worktree-files"
if [ -f "$extra" ]; then
  while IFS= read -r f || [ -n "$f" ]; do
    f=${f%$'\r'}
    case "$f" in "" | "#"*) continue ;; esac
    if [ -e "$main/$f" ] && [ ! -e "$path/$f" ]; then
      mkdir -p "$(dirname "$path/$f")"
      cp -R "$main/$f" "$path/$f"
      echo "wt-new: copied $f from the main checkout"
    fi
  done < "$extra"
fi
if command -v uv > /dev/null 2>&1; then
  (cd "$path" && uv sync -q) || echo "wt-new: uv sync failed; run it in $path" >&2
else
  echo "wt-new: uv is not on PATH; run \`uv sync\` in $path" >&2
fi
echo "wt-new: work in $path"
echo "        frontend: npm --prefix frontend ci   (first time)"
