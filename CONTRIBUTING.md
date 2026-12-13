# Contributing

Thanks for helping build Älgamo CRM. Read the [hard rules](docs/hard-rules.md) first. This file covers setup, conventions and checks.

## Prerequisites

- Python 3.11 via [uv](https://docs.astral.sh/uv/) (uv installs the version in `.python-version`)
- Node.js, version in `frontend/.nvmrc`
- Docker Desktop (Windows, macOS) or Docker Engine (Linux)

Local setup and commands: [README.md](README.md#local-development).

## Conventions

- **One issue per PR.** Branch name `issue/<n>-<slug>`, PR body contains `Closes #<n>`. Stay in scope: file anything else you find as a new issue.
- **Commit message** `<imperative summary> (#<issue-number>)`.
- **Before landing**, run every check in the [CI](#ci) table below locally.
- **Squash merge** into `main`.
- **Never force push** to any remote branch. Fix mistakes with new commits.
- Code, commits and PRs in English; UI copy in Swedish ([R5](docs/hard-rules.md#r5-swedish-ui-english-code)).
- No real customer data anywhere in the repo, including screenshots ([R2](docs/hard-rules.md#r2-no-real-data-in-the-repo)).
- Ask before adding a dependency.

## Stack and conventions

- **Backend:** Python 3.11, FastAPI, psycopg 3 with plain SQL, numbered SQL migrations, arq + Redis worker. Dependencies with uv (`uv sync --frozen` in CI and on the server).
- **Database:** PostgreSQL 16 with row-level security per organization. Conventions in [docs/database.md](docs/database.md).
- **Frontend:** React 18, TypeScript (strict), Vite, TanStack Query, React Router 7, Recharts, plain CSS with tokens in `frontend/src/styles/tokens.css`. npm with `package-lock.json`.
- **Hosting:** Hetzner (EU), systemd units behind host nginx. See [docs/architecture.md](docs/architecture.md).
- **Repository layout:**

  ```
  src/crm/          backend package (api/ = one router per area, core/ = cross-cutting helpers)
  tests/            unit/, integration/ (-m integration), factories/
  migrations/       NNNN_snake_case.sql
  frontend/         Vite + React app (src/lib, src/pages, src/components, src/styles)
                    e2e/: Playwright end-to-end specs (docs/testing.md)
  deploy/           server files (systemd, nginx, scripts)
  docs/             documentation, indexed in docs/README.md
  scripts/          repo maintenance scripts
  ```

- **SQL** only as parameterized queries (`%s`, `%(name)s`) or composed with `psycopg.sql`. Never build SQL with f-strings or concatenation (ruff `S608`).
- **Migrations:** numbers are allocated at landing time. If `main` gained a migration with your number, renumber your **unlanded** file. Never edit a migration that is on `main` or has been applied to any shared database; add a new one.
- **Dependencies:** no additional web frameworks, no ORMs, no CSS frameworks or component kits, no web fonts, no third-party scripts or analytics. Ask before adding any dependency.
- **Local development:** see [README.md](README.md#local-development). Local ports are Postgres `5437`, Redis `6380` and API `8020`.
- **Swedish UI terms** come from [docs/glossary.md](docs/glossary.md): Kunder, Företag, Kontaktpersoner, Affärer, Uppföljning, Papperskorg, Inställningar, …
- **Docs:** every new file under `docs/` is linked from [docs/README.md](docs/README.md).

## How to add …

These guides are written by the issues that introduce each mechanism. Until an issue lands, its guide does not exist yet.

- **A migration:** numbered SQL file in `migrations/`, applied with `uv run crm db-migrate`. Guide: `docs/database.md` (#4).
- **An endpoint:** router module under `src/crm/api/`, declared with `org_endpoint` and an isolation fixture. Guide: [Adding an org-scoped table or endpoint](#adding-an-org-scoped-table-or-endpoint).
- **An i18n key:** [docs/glossary.md](docs/glossary.md#adding-ui-text) (catalog, typed keys, `check-i18n`).
- **A seeder:** fictional data generators (#11).
- **A background job:** arq worker (#14).
- **A command-menu command:** app shell (#9).

## Adding an org-scoped table or endpoint

The isolation suite (`tests/integration/isolation/`, #20) checks every table and every org endpoint automatically, so a new one fails CI until it follows the rules below. Run it alone with `uv run pytest -m integration tests/integration/isolation -s` (it prints how many endpoints it covered).

**A table** (R3, R4). Start from [docs/architecture/org-table-template.sql](docs/architecture/org-table-template.sql), which gives you everything the schema contract checks:

- `organization_id uuid not null` with a foreign key to `organizations`, and an index whose first column is `organization_id`;
- `deleted_at` (soft delete) and, in the same migration, `select crm_enable_org_rls('<table>')` (ENABLE + FORCE row-level security and the policy) and `select crm_track_history('<table>', '<entity_type>')` (field history and the hard-delete block);
- no `DELETE` for `crm_app` (the default for new tables);
- the entity type registered in `src/crm/entities/registry.py`, with its catalogue keys in `sv.json` and `frontend/src/components/timeline/registryLabels.ts`.

A table that legitimately has no organization (very rare) goes into `GLOBAL_TABLES` in `src/crm/core/db_tables.py`. A table that legitimately skips one check (an append-only log has no `deleted_at`) gets an entry in `tests/integration/isolation/allowlist.py` with the reason; entries without a reason, or that are no longer needed, fail the suite.

**An endpoint.** Declare it with `org_endpoint(router, method, path, permission=..., kind="read" | "write" | "list", isolation=...)` on an `org_router()`:

- `isolation` is a fixture builder that receives the suite's fixtures `f` (Testbolaget A and B, `f.a` / `f.b`) and returns the request that names **organization B's** records: `isolation=lambda f: {"path": {"company_id": f.b.company.id}, "json": {...}}`. The suite calls it with A's session on A's slug and expects 404 (or 403 for a write the role may not do), no change to any of B's rows and none of B's ids in the response. A bulk endpoint that answers a foreign id with a 2xx no-op adds `"expect": "no_effect"`.
- An endpoint that takes no record ids uses `isolation=NO_RECORD_INPUT, reason="..."`.
- Records the fixture needs are built once per test by a builder in `tests/integration/isolation/fixtures.py`: `register_builder("company", builder)`, where the builder creates one record in each organization (`return {"a": ..., "b": ...}`) and registers its cleanup with `env.defer(...)`. Give both organizations the same names (`Ängsbacka AB`, `Åsa Öberg`), so a leak in a list or a search shows.
- The suite also calls every endpoint whose permission `read_only` lacks as a read-only member (expects 403 and no writes), and checks that list endpoints never return B's rows.

**A background job** that touches organization data runs in `system_tx(db, org_id)`; test it with `assert_job_isolated(owner_conn, job, ctx, org_a=f.a, org_b=f.b)` from `tests/integration/isolation/jobs.py`.

## CI

[`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs on every PR and every push to `main`. Every job is a required check on `main`:

| Job | What it checks | Run it locally |
|:--|:--|:--|
| `backend-lint` | ruff lint and format, `.env.example` matches `Settings`, every setting documented in `docs/secrets.md`, Actions pinned by SHA with top-level `permissions` | `uv run ruff check`, `uv run ruff format --check`, `uv run python scripts/check_env_example.py` |
| `backend-test` | unit tests | `uv run pytest` |
| `backend-integration` | integration tests against Postgres 16 and Redis 7, in three parallel shards (`CRM_TEST_SHARD`/`CRM_TEST_SHARDS`, see [docs/testing.md](docs/testing.md#ci-shards)); this check is green only when every shard passed | `uv run pytest -m integration -n auto` |
| `frontend` | typecheck, lint, format, `check-i18n`, tests, build | `npm run ci` in `frontend/` |
| `e2e` | Playwright against the built frontend, the API and the worker, seeded: phones at 360 px, the organization switch, offline and the service worker, an import; axe on every page visited | `npm run e2e` in `frontend/` ([testing.md](docs/testing.md#end-to-end-tests)) |
| `migrations` | names and contiguous numbering; merged migrations are never modified, renamed or deleted; all migrations apply to an empty database and a second run is a no-op | `uv run python scripts/check_migrations.py --base origin/main` |
| `secrets` | [gitleaks](https://github.com/gitleaks/gitleaks) over the PR commits (full history on `main`), with [`.gitleaks.toml`](.gitleaks.toml) | `gitleaks git --redact --config .gitleaks.toml .` |
| `guardrails` | the hard-rule checks below | `uv run python scripts/check_guardrails.py` |
| `audit` | known vulnerabilities in the locked Python and npm dependencies (ignores need a reason and expiry in `.github/audit-ignore.toml`) | `uvx pip-audit -r <(uv export --frozen --no-hashes --no-emit-project) --no-deps --disable-pip`, `npm audit` in `frontend/` |
| `nginx-config` | the CRM nginx server block in nginx 1.18: headers, caching, redirects, no query strings in logs | `bash tests/nginx/run.sh` (needs docker) |
| `analyze` (CodeQL workflow) | code scanning, Python and JavaScript/TypeScript, security-extended | Security → Code scanning |

New frontend checks go into the `ci` script in `frontend/package.json`, not into the workflow. Dependabot ([`.github/dependabot.yml`](.github/dependabot.yml)) opens weekly grouped updates for uv, npm and GitHub Actions.

### Guardrails

`scripts/check_guardrails.py` scans the tracked files (`git ls-files`, so `private/` and `.env` are never read). One module per rule in `scripts/guardrails/`:

- **R1** (`r1-scope-name`, `r1-send-endpoint`, `r1-smtp`, `r1-send-dependency`, #68): no send-capable scope (`FORBIDDEN_MAIL_SCOPES`), send call, SMTP or mail-sending library, and no mail-sending Python/npm dependency, in code and config (`.env.example` included). Markdown is exempt, and so is `src/crm/security/forbidden_scopes.py`, the single place that names them; the i18n catalogs and `src/crm/mail/guards.py` may name scopes (rule `r1-scope-name` only). Code that must check scopes imports that list instead of writing the strings. Background: [docs/email/never-send.md](docs/email/never-send.md).
- **R2** (`r2-email`, `r2-personnummer`, `r2-phone`, `r2-data-file`): email addresses only on reserved domains (`example.com`, `*.example`, `*.test`, `*.invalid`, `*.localhost`); no personnummer with a valid check digit; phone numbers in `tests/`, `src/crm/fictional/` and seed files only from the PTS fiction ranges; no tracked `xlsx/xls/csv/vcf/eml/msg/pst/mbox/dump` outside `tests/fixtures/` and `docs/**/examples/`. Output masks the value (`k***@f***.se`).
- **R2 in spreadsheets** (`r2-email`, `r2-personnummer`, `r2-spreadsheet`, #52, `spreadsheet_fixtures.py`): the same email and personnummer rules for every cell, formula, document property and leftover shared string of a tracked `.xlsx`/`.xlsm`, and for delimited files that are not UTF-8 (a Windows-1252 CSV). Findings name the file, sheet and cell, never the value; a workbook that cannot be read fails.
- **License** (`license-agpl`): no AGPL license headers.
- **Docs** (`docs-index`, `docs-links`): every `docs/**/*.md` is linked from [docs/README.md](docs/README.md); relative links in the docs, README and CONTRIBUTING.md point at existing files.

A false positive goes into [`guardrails.allowlist`](guardrails.allowlist) (TOML) with `rule`, `path` (glob), `pattern` (regex on the matched value) and a required `reason`. Prefer fixing the data: use fictional values instead of allowlisting.

### Never commit real data

The repository is public (R2), and a push cannot be fully taken back. Real spreadsheets, contact exports and mail files (a lead list, a partner organization's sponsor sheet, an Outlook export) stay **outside the checkout**, for example in `~/algamo-crm-data/`, or in `private/`, which is ignored. Never put them in `imports/` or `exports/` at the repository root: those folders are ignored too, but only as a safety net. `.gitignore` ignores `csv`, `tsv`, `xlsx`, `xls`, `xlsm`, `ods`, `vcf`, `zip` and other export formats everywhere except `tests/fixtures/` and `docs/**/examples/`, and the guardrails above fail on a tracked data file outside those folders and on real-looking emails or personnummer inside them.

Import tests use the fictional set in [tests/fixtures/import/](tests/fixtures/import/README.md). Change it through its generator and commit the script and its output together:

```bash
uv run python scripts/fixtures/build_import_fixtures.py
```

The output is byte-for-byte reproducible; `tests/unit/test_import_fixtures.py` fails if the committed files differ from what the script writes.

## Repository settings (manual, for the owner)

Secret scanning, push protection, private vulnerability reporting, Dependabot, code scanning and the rules on `main` are set in GitHub, not in code: checklist and verification in [docs/security/github-settings.md](docs/security/github-settings.md).
