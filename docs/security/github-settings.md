# GitHub repository settings

The security settings of `Adamact/Algamo-CRM` that live in GitHub, not in the code. They are set by hand by the owner; this page is the checklist and how to verify each one. Re-check at every milestone.

## Code security (Settings → Code security)

| Setting | Value | Verify |
|:--|:--|:--|
| Private vulnerability reporting | Enabled | [SECURITY.md](../../SECURITY.md) shows under Security → Policy; "Report a vulnerability" button visible |
| Dependency graph | Enabled | |
| Dependabot alerts | Enabled | Security → Dependabot |
| Dependabot security updates | Enabled | PRs for vulnerable dependencies appear automatically |
| Secret scanning | Enabled | `gh api repos/Adamact/Algamo-CRM --jq .security_and_analysis` shows `secret_scanning: enabled` |
| Push protection | Enabled | Same, `secret_scanning_push_protection: enabled`; a push with a fake provider token on a throwaway branch is blocked |
| Code scanning | Advanced setup: `.github/workflows/codeql.yml` (#102) | Security → Code scanning lists Python and JavaScript/TypeScript; do **not** also enable "default setup" (it conflicts with the workflow) |

Version updates are configured in `.github/dependabot.yml` (grouped minor+patch, at most 5 open PRs per ecosystem, Actions monthly).

## Ruleset on `main` (Settings → Rules → Rulesets)

Replaces the classic branch protection described in earlier versions of CONTRIBUTING.md.

| Rule | Value |
|:--|:--|
| Target | Default branch (`main`) |
| Restrict deletions | On |
| Block force pushes | On |
| Require linear history | On |
| Require status checks to pass | `backend-lint`, `backend-test`, `backend-integration` (green only when all its shards passed, #364), `frontend`, `migrations`, `secrets`, `guardrails` (the R1 no-send and R2 real-data scan), `audit`, `nginx-config`, `analyze (python)`, `analyze (javascript-typescript)` |
| Require approvals | **No**: the sole maintainer cannot approve their own PRs |

**Decision needed: pull requests vs. direct landing.** The issue asks for "require a pull request before merging". The current working agreement is the opposite: sessions land each issue as one commit directly on `main` and fix a red run with a new commit. Both cannot be true at once. Options:

1. **Require PRs for everyone, no bypass.** Every change, including the sessions', goes through a PR whose checks must pass before merge. Safest; the sessions' landing steps change back to PRs.
2. **Require PRs, with a bypass for the repository admin role** ("Always"). Pushes made with the owner's credentials (the sessions use them) may still go directly to `main`; everyone else needs a PR. Checks then run after the push for direct landings, as today.
3. **No PR requirement, status checks only** on pushes. Same as today plus the other rules.

**Today (from #5):** classic branch protection with all CI jobs required, linear history, no force pushes and no deletions, and the sessions' direct pushes go through, so admins are not enforced: effectively option 2. Moving to a ruleset keeps that behaviour with option 2.

Until the owner picks one, enforce at least: restrict deletions, block force pushes and linear history (they fit every option).

Export the active ruleset for the record: `gh api repos/Adamact/Algamo-CRM/rulesets` then `gh api repos/Adamact/Algamo-CRM/rulesets/<id>`.

## Checklist

| Item | Done |
|:--|:--|
| Private vulnerability reporting, Dependabot alerts and security updates enabled | Reporting and alerts: #5 (security updates: check) |
| Secret scanning and push protection enabled; push-protection test on a throwaway branch | Enabled in #5 (test: pending) |
| CodeQL results visible for both languages on a PR and on `main` | |
| Ruleset on `main` per the table above (option chosen: …) | |
| `guardrails` (R1) listed as a required check | |
| `audit` job fails on a known-vulnerable pinned test dependency on a throwaway branch | |
