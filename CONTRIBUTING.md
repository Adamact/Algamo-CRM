# Contributing

Thanks for helping build Älgamo CRM. The **workflow and the hard rules** are in [CLAUDE.md](CLAUDE.md); read it first. This file only covers setup and conventions for humans.

## Prerequisites

- Python 3.11 via [uv](https://docs.astral.sh/uv/) (uv installs the version in `.python-version`)
- Node.js, version in `frontend/.nvmrc`
- Docker Desktop (Windows, macOS) or Docker Engine (Linux)

Local setup and commands: [README.md](README.md#local-development).

## Conventions

- **One issue per PR.** Branch name `issue/<n>-<slug>`, PR body contains `Closes #<n>`. See the [issue workflow](CLAUDE.md#issue-workflow-one-issue-per-session).
- **Squash merge** into `main`.
- **Never force push** to any remote branch. Fix mistakes with new commits.
- Code, commits and PRs in English; UI copy in Swedish ([R5](CLAUDE.md#r5-swedish-ui-english-code)).
- No real customer data anywhere in the repo, including screenshots ([R2](CLAUDE.md#r2-no-real-data-in-the-repo)).
- Ask before adding a dependency.

## How to add …

These guides are written by the issues that introduce each mechanism. Until an issue lands, its guide does not exist yet.

- **A migration:** numbered SQL file in `migrations/`, applied with `uv run crm db-migrate`. Guide: `docs/database.md` (#4).
- **An endpoint:** router module under `src/crm/api/`, org-scoped with a cross-org test. Guide: `docs/database.md` (#4) and the multi-tenant helpers (#16).
- **An i18n key:** [docs/glossary.md](docs/glossary.md#adding-ui-text) (catalog, typed keys, `check-i18n`).
- **A seeder:** fictional data generators (#11).
- **A background job:** arq worker (#14).
- **A command-menu command:** app shell (#9).

## CI

[`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs on every PR and every push to `main`. Every job is a required check on `main`:

| Job | What it checks | Run it locally |
|:--|:--|:--|
| `backend-lint` | ruff lint and format, `.env.example` matches `Settings` | `uv run ruff check`, `uv run ruff format --check`, `uv run python scripts/check_env_example.py` |
| `backend-test` | unit tests | `uv run pytest` |
| `backend-integration` | integration tests against Postgres 16 and Redis 7 | `uv run pytest -m integration -n auto` |
| `frontend` | typecheck, lint, format, `check-i18n`, tests, build | `npm run ci` in `frontend/` |
| `migrations` | names and contiguous numbering; merged migrations are never modified, renamed or deleted; all migrations apply to an empty database and a second run is a no-op | `uv run python scripts/check_migrations.py --base origin/main` |
| `secrets` | [gitleaks](https://github.com/gitleaks/gitleaks) over the PR commits (full history on `main`), with [`.gitleaks.toml`](.gitleaks.toml) | `gitleaks git --redact --config .gitleaks.toml .` |
| `guardrails` | the hard-rule checks below | `uv run python scripts/check_guardrails.py` |

New frontend checks go into the `ci` script in `frontend/package.json`, not into the workflow. Dependabot ([`.github/dependabot.yml`](.github/dependabot.yml)) opens weekly grouped updates for uv, npm and GitHub Actions.

### Guardrails

`scripts/check_guardrails.py` scans the tracked files (`git ls-files`, so `private/` and `.env` are never read). One module per rule in `scripts/guardrails/`:

- **R1** (`r1-mail-strings`, `r1-mail-imports`, `r1-mail-dependencies`): no send scope (`FORBIDDEN_MAIL_SCOPES`), send endpoint, mail-sending import or mail-sending Python/npm dependency in code and config. Markdown is exempt, and so is `src/crm/security/forbidden_scopes.py`, the single place that names them. Code that must check scopes imports that list instead of writing the strings.
- **R2** (`r2-email`, `r2-personnummer`, `r2-phone`, `r2-data-file`): email addresses only on reserved domains (`example.com`, `*.example`, `*.test`, `*.invalid`, `*.localhost`); no personnummer with a valid check digit; phone numbers in `tests/`, `src/crm/fictional/` and seed files only from the PTS fiction ranges; no tracked `xlsx/xls/csv/vcf/eml/msg/pst/mbox/dump` outside `tests/fixtures/` and `docs/**/examples/`. Output masks the value (`k***@f***.se`).
- **License** (`license-agpl`): no AGPL license headers.
- **Docs** (`docs-index`, `docs-links`): every `docs/**/*.md` is linked from [docs/README.md](docs/README.md); relative links in the docs, README, CLAUDE.md and CONTRIBUTING.md point at existing files.

A false positive goes into [`guardrails.allowlist`](guardrails.allowlist) (TOML) with `rule`, `path` (glob), `pattern` (regex on the matched value) and a required `reason`. Prefer fixing the data: use fictional values instead of allowlisting.

## Repository settings checklist (manual, for the owner)

- [x] Branch protection on `main` (#5): all CI jobs required, linear history, no force pushes, no deletions.
- [x] Secret scanning and push protection enabled.
- [x] Private vulnerability reporting enabled.
- [x] Dependabot alerts enabled (Dependabot version updates are configured in #5).
