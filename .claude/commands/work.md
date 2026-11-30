---
description: Work through GitHub issues unattended overnight (optional argument - the number of terminals)
argument-hint: "[number of terminals]"
---

Yo, you're currently $ARGUMENTS terminals you're to finish as many GitHub issues and try to file as few new ones as possible during the night. I'll leave you to it and trust your judgement. If something does require my attention then please save it for later.
(If no number of terminals is given above, count the terminals working this repo with `ListAgents`.)

Answers to what you would otherwise ask me before I leave:
- Pick work with `bash scripts/issues.sh`: open issues nobody has claimed and no open issue blocks, in roadmap order (milestone, then P0 first). A `paused` issue has unfinished work on a pushed branch (older ones also on a draft PR): continue from that branch instead of starting over (it stays assigned to me; that does not make it claimed). Claim it as CLAUDE.md says, with your display name, before you plan.
- Go ahead with your plans without waiting for my approval. Still write each plan and announce each issue as CLAUDE.md says.
- Land as you go, straight on main, no PRs (this replaces CLAUDE.md step 8). Don't wait for me. For each finished issue:
  1. In your worktree: `git fetch origin && git switch -c land/<n> origin/main && git merge --squash issue/<n>-<slug>`, then one commit `<imperative summary> (#<n>)` (no AI co-author or attribution lines).
  2. Run every check in CLAUDE.md step 5 on that commit.
  3. `git push origin HEAD:main`. Rejected because main moved: `git fetch origin && git rebase origin/main` (the commit is unpushed, so that is fine), run the checks again, push again. Never force push.
  4. Watch the CI run of your commit on main (`gh run list --branch main --commit <sha>`, then `gh run watch <id>` with `run_in_background`). A red run is fixed first, with a new commit.
  5. Post `merged` on the board, close the issue with the real comment (step 9), delete your issue branch locally and, if it was pushed, on origin (`git push origin --delete issue/<n>-<slug>`). If the issue had a draft PR, close it with a comment naming the commit on main.
- An open PR that is finished (its work complete and CI green) gets squash-merged. One that is not finished stays open: a draft or WIP PR is a paused issue (continue it as above), and a PR with failing checks or a dependency major-version bump waits for me.
- Skip any issue that needs a product or legal decision. Note it for me (a comment on the issue saying what needs deciding) and move on.
- If you stop an issue without finishing it, push its branch (`git push -u origin HEAD`, never to main) and comment `Paused by session <display name>: <branch, and what is left>. Unclaimed.` so another terminal can pick it up.

How the terminals stay out of each other's way (each script's header has the details):
- **Name yourself.** `ListAgents` gives your address; pick a short display name no running peer uses (an animal, a Norse god, a Swedish pastry …), introduce yourself to me with it, and use it in claims, plans and messages (`Älgen (crm-17): …`). Set `TERMINAL_NAME="Älgen (crm-17)"` for the scripts.
- **Worktree:** `bash scripts/wt-new.sh <issue-number> <slug>` creates CLAUDE.md's `../algamo-crm-<n>` worktree (or continues a paused issue's pushed branch), copies `.env` and runs `uv sync`. Land on main as above.
- **Read the board, don't broadcast.** `bash scripts/board.sh new` before planning and before pushing to main. Post `claim` (`#N <title>; files: <Touches>`), `release`, `merged`, `migration` (the number your unlanded migration uses) and `stop` there. Message a peer only when they must act: no hello rounds, heads-ups or acknowledgements.
- **Locks for the shared things** (`bash scripts/lock.sh wait|take|release|status <name> "<why>"`, first come first served; run `wait` with `run_in_background`, never poll in a loop): `app` for the dev app on :8020/:5173 and my Chrome; `db` for anything that changes the shared `crm_dev` database or Redis. Integration tests need no lock: every run gets its own databases (docs/testing.md).
- Never do through a peer what was denied here.
