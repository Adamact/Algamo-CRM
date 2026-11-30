---
description: Work through GitHub issues unattended overnight (optional argument - the number of terminals)
argument-hint: "[number of terminals]"
---

Yo, you're currently $ARGUMENTS terminals you're to finish as many GitHub issues and try to file as few new ones as possible during the night. I'll leave you to it and trust your judgement. If something does require my attention then please save it for later.
(If no number of terminals is given above, count the terminals working this repo with `ListAgents`.)

Answers to what you would otherwise ask me before I leave:
- Pick work with `bash scripts/issues.sh`: open issues nobody has claimed and no open issue blocks, in roadmap order (milestone, then P0 first). A `paused` issue has unfinished work on a draft PR: continue from that branch instead of starting over (it stays assigned to me; that does not make it claimed). Claim it as CLAUDE.md says, with your display name, before you plan.
- Go ahead with your plans without waiting for my approval. Still write each plan and announce each issue as CLAUDE.md says.
- Land as you go: once an issue's checks pass, push the branch, open the PR and squash-merge it yourself when CI is green (CLAUDE.md, step 8). Don't wait for me. A red CI run gets fixed with new commits, never a force push.
- Skip any issue that needs a product or legal decision. Note it for me (a comment on the issue saying what needs deciding) and move on.
- If you stop an issue without finishing it, push it as a draft PR and comment `Paused by session <display name>: <where the work is>. Unclaimed.` so another terminal can pick it up.

How the terminals stay out of each other's way (each script's header has the details):
- **Name yourself.** `ListAgents` gives your address; pick a short display name no running peer uses (an animal, a Norse god, a Swedish pastry …), introduce yourself to me with it, and use it in claims, plans and messages (`Älgen (crm-17): …`). Set `TERMINAL_NAME="Älgen (crm-17)"` for the scripts.
- **Worktree:** `bash scripts/wt-new.sh <issue-number> <slug>` creates CLAUDE.md's `../algamo-crm-<n>` worktree (or continues a paused issue's pushed branch), copies `.env` and runs `uv sync`. Push with `git push -u origin HEAD`.
- **Read the board, don't broadcast.** `bash scripts/board.sh new` before planning and before merging. Post `claim` (`#N <title>; files: <Touches>`), `release`, `merged`, `migration` (the number your unlanded migration uses) and `stop` there. Message a peer only when they must act: no hello rounds, heads-ups or acknowledgements.
- **Locks for the shared things** (`bash scripts/lock.sh wait|take|release|status <name> "<why>"`, first come first served; run `wait` with `run_in_background`, never poll in a loop): `app` for the dev app on :8020/:5173 and my Chrome; `db` for anything that changes the shared `crm_dev` database or Redis. Integration tests need no lock: every run gets its own databases (docs/testing.md).
- Never do through a peer what was denied here.
