# CLAUDE.md

Instructions for every Claude Code session (and every human) working on Älgamo CRM. This file is the single source of truth for the **issue workflow** and the **hard rules**. [CONTRIBUTING.md](CONTRIBUTING.md) and the PR template link here instead of repeating it.

Älgamo CRM is a multi-organization CRM built first for Älgamo Software AB. Several sessions work on it in parallel, one GitHub issue each. Start with the roadmap issue (#157) to see the backlog.

## Issue workflow (one issue per session)

1. **Claim before planning.** Pick an open issue whose dependencies ("Blocked by", "Dependencies") are closed. Check that nobody else claimed it: no assignee and no "Claimed by" comment. Claim it: assign `Adamact` and comment `Claimed by session <worktree-name> (<date>)`. Never work on an unclaimed issue.
2. **Plan, then wait.** Read the issue fully (Context, Scope, Touches, Acceptance criteria). Post the plan in the session and get Adam's approval **before the first edit**, unless Adam has told the session to proceed without a plan review. If the plan needs files outside the issue's Touches list that another open, claimed issue lists, say so in the plan.
3. **One git worktree per session:** `git worktree add ../algamo-crm-<issue-number> -b issue/<issue-number>-<slug> origin/main`. Never edit the main checkout. One issue at a time per session.
4. **Stay in scope.** Anything out of scope that you discover is filed as a **new GitHub issue** (same sections as the feature form, labels and milestone from the existing lists) and linked in the closing comment. Do not fix it on the side.
5. **Checks before landing.** All must pass:
   - `uv run ruff check`
   - `uv run ruff format --check`
   - `uv run pytest`, plus `uv run pytest -m integration` when SQL, migrations or endpoints changed
   - `uv run python scripts/check_guardrails.py` (hard rules R1/R2, docs index; see [CONTRIBUTING.md](CONTRIBUTING.md#guardrails))
   - in `frontend/`: `npm run ci` (typecheck, lint, format check, tests, build)
6. **Migrations in parallel.** Migration numbers are allocated at landing time. If `origin/main` gained a migration with your number, renumber your **unlanded** file before landing. Never edit a migration that is on `main` or has been applied to any shared database.
7. **Commit per issue.** One commit (or a small, clean series) per issue, message `<imperative summary> (#<issue-number>)`. Commits use the repo's git identity. **No AI co-author or attribution lines in commits or PRs** (no `Co-Authored-By: Claude`, no "Generated with Claude Code").
8. **Land.**
   - Rebase your local, **unpushed** branch on `origin/main` and re-run the checks.
   - Push the branch and open a PR whose body contains `Closes #<n>`, a summary, how it was verified and any deviations from the issue.
   - If `main` moves after you pushed, `git merge origin/main` into the branch. Never rebase commits that are already pushed.
   - The session squash-merges its own PR once all checks pass (`gh pr merge --squash --delete-branch`). This is Adam's standing decision (2026-11-30); Adam can still review any PR afterwards.
   - **Never force push** to any remote branch (`--force`, `--force-with-lease`, `+refspec`). Fix problems with new commits or a fresh branch and PR.
9. **Close with a real comment.** What was done, how it was verified (commands, test names), deviations from the issue, and links to follow-up issues. Then remove the worktree (`git worktree remove ../algamo-crm-<n>`) and delete the local branch.

## Hard rules

These rules are not negotiable. Each one names where it is enforced. "(#n)" is the issue that adds the enforcement; until it lands, the rule holds by review.

### R1 Never send email

The CRM prepares drafts (recipient, subject, body) and opens them in the user's own mail client. A human presses Send.

- **Never request Microsoft Graph `Mail.Send`**, `Mail.Send.Shared` or the `https://graph.microsoft.com/.default` scope. Never request Gmail send-capable scopes (`gmail.send`, `gmail.compose`, `https://mail.google.com/`).
- Drafts are created with delegated `Mail.ReadWrite` (`POST /me/messages`) and opened via the message `webLink`. Fallbacks: a `.eml` file with `X-Unsent: 1`, or a `mailto:` link.
- Never call `/sendMail` or `/messages/{id}/send`.
- The app sends no system email either. Invites and password resets are copyable links or drafts.
- No SMTP and no mail-sending library (`smtplib`, `aiosmtplib`, `fastapi-mail`, SendGrid, Resend, Postmark, Mailjet, SES, `nodemailer`, …).

**Enforced by:** the `guardrails` CI job ([scripts/guardrails/r1_mail.py](scripts/guardrails/r1_mail.py)) and `FORBIDDEN_MAIL_SCOPES` in [src/crm/security/forbidden_scopes.py](src/crm/security/forbidden_scopes.py) (#5); the runtime scope check in the OAuth scope builder (#7).

### R2 No real data in the repo

The repository is public.

- Seeds and fixtures are fictional only: reserved domains (`example.com`, `*.example`, `*.test`, `*.invalid`), fiction phone number ranges, invalid organization and personal identity numbers.
- Real export files (Excel, CSV, vCard, saved mail) live only in the gitignored `private/` folder.
- Secrets live only in the local `.env` and in the env file on the server. Never in code, docs, issues, PRs, screenshots or prompts that end up in commits.

**Enforced by:** `.gitignore` (#3); gitleaks ([.gitleaks.toml](.gitleaks.toml)) and the R2 data rules in `guardrails` ([scripts/guardrails/r2_data.py](scripts/guardrails/r2_data.py)) (#5).

### R3 Tenant isolation

- Every business table has `organization_id uuid not null`.
- Postgres row-level security with `FORCE ROW LEVEL SECURITY` on every business table.
- The app connects as a non-superuser role without `BYPASSRLS` (`crm_app`) and refuses to start otherwise.
- The organization is set per transaction with `set_config('app.current_org_id', …, true)` (the `SET LOCAL` equivalent).
- Queries **also** filter explicitly by `organization_id`.
- Every org-scoped endpoint gets an automated cross-org test.

**Enforced by:** the role guard and global-table allowlist (#4); the tenancy helpers and isolation harness in the multi-tenant epic (#15, #16, #20).

### R4 History for everything

- Every mutation writes field-level change history: actor, organization, entity type and id, action, field, old → new value, timestamp.
- Every mutating request writes the append-only audit log.
- Deletes are soft (`deleted_at`, `deleted_by`) and can be restored from Papperskorg. Hard delete only through the audited GDPR erasure flow.

**Enforced by:** the history trigger and audit middleware in the multi-tenant epic (#18, #21).

### R5 Swedish UI, English code

- Code, identifiers, comments, commits, issues and PRs are in English.
- All UI copy is Swedish and comes from the i18n catalog; no string literals in components. English UI is added later.
- The API returns error **codes**, never Swedish sentences.

**Enforced by:** the i18n catalog and `check-i18n` script (#6).

### R6 EU only

Hosting is Adam's existing Hetzner server in the EU. Any new service that stores or processes CRM data needs an EU location and a row in `docs/hosting.md`.

**Enforced by:** review; `docs/hosting.md` (#12).

### R7 Offert is a deal stage

"Offert skickad" is a deal stage, not an entity, until the Later issue that adds the Offert entity (#119).

**Enforced by:** review.

### R8 Follow-ups prepare, humans send

The follow-up queue prepares drafts. Never auto-send and never schedule a send.

**Enforced by:** R1 enforcement (no send scope exists to use); review.

### R9 One contact at a time

Outreach in v0.x is one contact at a time. Batch drafts and newsletters are Later.

**Enforced by:** review.

## Stack and conventions

- **Backend:** Python 3.11, FastAPI, psycopg 3 with plain SQL, numbered SQL migrations, arq + Redis worker. Dependencies with uv (`uv sync --frozen` in CI and on the server).
- **Database:** PostgreSQL 16 with row-level security per organization. Conventions in `docs/database.md` (#4).
- **Frontend:** React 18, TypeScript (strict), Vite, TanStack Query, React Router 7, Recharts, plain CSS with tokens in `frontend/src/styles/tokens.css`. npm with `package-lock.json`.
- **Hosting:** Hetzner (EU), systemd units behind host nginx at `crm.algamo.se`. See [docs/architecture.md](docs/architecture.md).
- **Repository layout:**

  ```
  src/crm/          backend package (api/ = one router per area, core/ = cross-cutting helpers)
  tests/            unit/, integration/ (-m integration), factories/
  migrations/       NNNN_snake_case.sql
  frontend/         Vite + React app (src/lib, src/pages, src/components, src/styles)
  deploy/           server files (systemd, nginx, scripts)
  docs/             documentation, indexed in docs/README.md
  scripts/          repo maintenance scripts (Python)
  ```

- **SQL** only as parameterized queries (`%s`, `%(name)s`) or composed with `psycopg.sql`. Never build SQL with f-strings or concatenation (ruff `S608`).
- **Migrations:** never edit an applied migration; add a new one.
- **Dependencies:** no additional web frameworks, no ORMs, no CSS frameworks or component kits, no web fonts, no third-party scripts or analytics. **Ask Adam before adding any dependency.**
- **Local development:** see [README.md](README.md#local-development). Local ports are Postgres `5437`, Redis `6380` and API `8020`.
- **Swedish UI terms** come from [docs/glossary.md](docs/glossary.md): Kunder, Företag, Kontaktpersoner, Affärer, Uppföljning, Papperskorg, Inställningar, …
- **Docs:** every new file under `docs/` is linked from [docs/README.md](docs/README.md).
