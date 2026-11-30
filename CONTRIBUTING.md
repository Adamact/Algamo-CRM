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

## Repository settings checklist (manual, for the owner)

- [ ] Branch protection on `main` once CI exists (#5): all CI jobs required, linear history, no force pushes, no deletions.
- [x] Secret scanning and push protection enabled.
- [x] Private vulnerability reporting enabled.
- [x] Dependabot alerts enabled (Dependabot version updates are configured in #5).
