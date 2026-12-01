## Summary

<!-- What changed and why. -->

Closes #

## How verified

<!-- Commands run, test names, manual steps. -->

## Screenshots

<!-- UI changes only. Fictional data only. -->

## Deviations from the issue

<!-- Anything done differently from the issue's Scope, and follow-up issues filed. -->

## Checklist

Hard rules are in [docs/hard-rules.md](https://github.com/Adamact/Algamo-CRM/blob/main/docs/hard-rules.md).

- [ ] **R1** No `Mail.Send` (or other send) scope, send endpoint or mail-sending library.
- [ ] This PR does not add any capability to send email ([docs/email/never-send.md](https://github.com/Adamact/Algamo-CRM/blob/main/docs/email/never-send.md)).
- [ ] **R2** No real customer data or secrets in code, fixtures, docs or screenshots.
- [ ] **R3** New tables have `organization_id`, RLS with `FORCE ROW LEVEL SECURITY`, and a cross-org test.
- [ ] **R4** Mutations write field history and audit log; deletes are soft.
- [ ] **R5** UI strings are in the Swedish catalog; code and PR are in English.
- [ ] **R6** Any new service that touches CRM data is EU-hosted and listed in `docs/hosting.md`.
- [ ] New export/import/draft/public endpoint uses `rate_limit` (see docs/security/rate-limits.md).
- [ ] Does this change affect the threat model? If yes, update `docs/security/threat-model.md`.
- [ ] Checks pass: ruff, pytest (and `-m integration` when SQL changed), `npm run ci`.
