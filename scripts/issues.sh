#!/usr/bin/env bash
# Open issues with their claim and blocked state, in one GitHub call.
#
# Finding a free issue otherwise means one `gh issue view N` per issue, and
# their output in the terminal's context. This asks GitHub once (GraphQL)
# and prints one short line per issue, in roadmap order: milestone, then
# priority (P0 first), then issue number.
#
# Usage:
#   scripts/issues.sh [N]            the first N issues you may take (default 40)
#   scripts/issues.sh all [N]        every open issue with its state
#   scripts/issues.sh mine           issues claimed by you ($TERMINAL_NAME, else your worktree's name)
#   scripts/issues.sh <regex> [N]    issues you may take whose title matches (case-insensitive)
#
# States (CLAUDE.md, "Issue workflow"; .claude/commands/work.md):
#   free        no open claim
#   paused      the last claim comment is "Paused by session ...": unfinished
#               work is on a draft PR; continue from its branch
#   claimed: <name> <date>   the newest "Claimed by session <name>" comment,
#               not cancelled by a later "Released by" / "Paused by" comment
#   blocked by #N            a "Blocked by:" line in the body names an issue that is still open
#   tracking    an epic or the roadmap; never worked on directly
# "Issues you may take" are free or paused, and not blocked.
set -uo pipefail

mode=${1:-free}
limit=${2:-40}
case "$mode" in '' | *[!0-9]*) ;; *) limit=$mode; mode=free ;; esac
case "$limit" in '' | *[!0-9]*) echo "issues: N is a number" >&2; exit 2 ;; esac

repo=$(gh repo view --json nameWithOwner --jq .nameWithOwner 2>/dev/null) || {
  echo "issues: gh cannot see the repository (gh auth status?)" >&2
  exit 2
}

# Every open issue, with its body (for "Blocked by:"), labels, milestone and
# last 30 comments (a claim is always recent). `gh --paginate` needs the
# cursor variable to be called $endCursor.
query='query($owner:String!,$name:String!,$endCursor:String){repository(owner:$owner,name:$name){
  issues(states:OPEN,first:100,after:$endCursor){
    pageInfo{hasNextPage endCursor}
    nodes{number title body milestone{number} labels(first:20){nodes{name}}
      comments(last:30){nodes{body createdAt}}}}}}'

# One line per issue: number|milestone|priority|state|blockers|title
jq_lines='.data.repository.issues.nodes[] |
  ( [ .labels.nodes[].name ] ) as $labels |
  ( [ .comments.nodes[] | select(.body|test("^(Claimed|Released|Paused|Unclaimed) by (session|terminal)";"i")) ] | last ) as $c |
  ( if ($labels|index("type: epic")) != null or (.title|test("^(Epic|Roadmap)\\b";"i")) then "tracking"
    elif $c == null then "free"
    elif ($c.body|test("^Paused";"i")) then "paused"
    elif ($c.body|test("^(Released|Unclaimed)";"i")) then "free"
    else "claimed: " + ((($c.body | capture("^Claimed by (session|terminal) (?<who>[^(\\n,:]*)";"i") | .who | rtrimstr(" ")) // "") | if . == "" then "?" else . end) + " " + ($c.createdAt[0:10])
    end ) as $state |
  ( [ (.body // "") | scan("[Bb]locked by[^\\n]*") | scan("#[0-9]+") ] | join(" ") ) as $blockers |
  ( [ $labels[] | select(startswith("priority: P")) | ltrimstr("priority: P") ] | first // "9" ) as $prio |
  "\(.number)|\(.milestone.number // 9)|\($prio)|\($state)|\($blockers)|\(.title)"'

lines=$(gh api graphql --paginate -F owner="${repo%/*}" -F name="${repo#*/}" -f query="$query" --jq "$jq_lines") || {
  echo "issues: the GitHub query failed" >&2
  exit 2
}

# Your display name: from $TERMINAL_NAME ("Älgen (crm-17)" -> "Älgen"), else
# your worktree's name.
me=${TERMINAL_NAME:-$(basename "$(git rev-parse --show-toplevel 2>/dev/null)")}
me=${me%% (*}
if [ "$mode" = mine ] && [ -z "$me" ]; then
  echo "issues: set TERMINAL_NAME first" >&2
  exit 2
fi

# Two passes: a blocker counts only while it is itself open, and the open
# issues span several result pages.
printf '%s\n' "$lines" | awk -F'|' -v mode="$mode" -v me="claimed: $me " '
  NF >= 6 {
    n++
    num[n] = $1; ms[n] = $2; pr[n] = $3; st[n] = $4; bl[n] = $5
    t = $6
    for (i = 7; i <= NF; i++) t = t "|" $i # a "|" in the title
    ti[n] = t
    open["#" $1] = 1
  }
  END {
    for (i = 1; i <= n; i++) {
      blocked = ""
      k = split(bl[i], b, " ")
      for (j = 1; j <= k; j++)
        if ((b[j] in open) && index(blocked, b[j] ",") == 0 && b[j] != "#" num[i]) blocked = blocked b[j] ","
      sub(/,$/, "", blocked)
      s = st[i]
      takeable = (s == "free" || s == "paused") && blocked == ""
      if (blocked != "" && s != "tracking") s = (s == "free" ? "" : s ", ") "blocked by " blocked
      if (mode == "all") keep = 1
      else if (mode == "mine") keep = index(tolower(s), tolower(me)) == 1
      else if (mode == "free") keep = takeable
      else keep = takeable && tolower(ti[i]) ~ tolower(mode)
      if (!keep) continue
      t = ti[i]
      if (length(t) > 90) t = substr(t, 1, 87) "..."
      printf "%d|%d|%06d|%s\n", ms[i], pr[i], num[i], sprintf("#%-5s %-28s %s", num[i], s, t)
    }
  }' | sort -t'|' -k1,1n -k2,2n -k3,3 | cut -d'|' -f4- | awk -v n="$limit" '
  NR <= n { print }
  END { if (NR > n) printf "(%d more; pass a larger N)\n", NR - n }'
