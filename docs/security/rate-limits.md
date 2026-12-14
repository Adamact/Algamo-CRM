# Rate limits

Expensive and sensitive endpoints are rate limited per user, per organization, per IP prefix or per API key (#109, `src/crm/security/ratelimit.py`). A script or a hijacked account cannot pull an organization's data out in minutes or exhaust Microsoft Graph for everyone. Several members of a partner organization behind one campus or office NAT are not blocked: per-IP limits exist only on public endpoints and are generous. The real protection is per user and per org.

Login throttling is separate (per account and IP prefix, in Postgres: #8, #107); each attempt is counted before the password is checked, serialized per account, so parallel guesses cannot race past the lock. The Docker deployment's Caddy has no flood limits of its own, so the public auth routes, CSP reports and health have per-IP buckets in the app (security review 2026-12-06).

## How it works

- A fixed window in Redis: `INCR` and `EXPIRE` in one `MULTI` transaction, one round trip per request. Keys are `crm:rl:<bucket>:<scope>:<id>:<window start>` and expire on their own. `<id>` is a user, organization or inbound form endpoint id, or for IPs a keyed hash (SESSION_SECRET) of the /24 or /48 prefix, never a plain address or email. A window edge can allow up to twice the burst, which is acceptable at this scale.
- Over the limit: **429** `rate_limited`, with `Retry-After` and `retry_after` in seconds. The frontend shows the toast "För många förfrågningar. Försök igen om en stund."
- Every refusal is logged as `rate_limited` with bucket, scope and id (no PII). The third refusal of one user within an hour on `export`, `org_export` or `gdpr_export` writes `security.export_rate_limited` to the audit log (user id, bucket, count).
- **Redis down: fail open.** Requests go through, `ratelimit_unavailable` is logged, and the limiter stops asking Redis for 5 seconds at a time. The health endpoint reports the queue (Redis) as degraded.
- Overrides: the `RATE_LIMITS` setting (JSON), e.g. `RATE_LIMITS={"export": {"limit": 20, "window_seconds": 3600}}`. Unknown buckets or keys are refused when the settings load. Restart the API to apply.

## Buckets

| Bucket | Limit | Per | Used by |
|:--|:--|:--|:--|
| `export` | 10 per hour | user | CSV/Excel view export (IMP) |
| `org_export` | 3 per day | org | Full organization backup archive (IMP) |
| `gdpr_export` | 10 per hour | user | GDPR export (#115) |
| `gdpr_erasure` | 20 per hour | org | GDPR erasure (#116) |
| `newsletter_suppression_check` | 30 per hour | user | `POST /api/o/{org_slug}/newsletter/suppressions/check` (#138): one address at a time, so the marketing suppression list cannot be probed in bulk |
| `import` | 20 per hour | org | Import upload and commit (IMP) |
| `draft_create` | 30 per minute | user | "Skapa utkast" / "Öppna utkast", Graph draft creation (MAIL); also making and starting an outreach batch and "Försök igen" (#144), whose drafts the worker then creates at most one per second per mailbox |
| `imap_connect` | 10 per 15 minutes | user | "Anslut via IMAP" and "Uppdatera lösenord" (#126): each one is a connection test that logs in to the member's mail server, so the CRM cannot be used to guess a mailbox's password |
| `attachment_upload` | 60 per hour | user | "Ladda upp PDF" on a quote (#122): up to 10 MB each, written to the server's disk |
| `invite_create` | 30 per hour | org | `POST /api/o/{org_slug}/invitations` (#24) |
| `invite_accept` | 10 per 10 minutes | IP prefix | `/api/invitations/{token}…`, public joining (#25) |
| `password_reset` | 10 per 10 minutes | IP prefix | `POST /api/auth/password-reset/{token}` (#25) |
| `public_default` | 60 per minute | IP prefix | Other public endpoints that opt in (admin-consent helper, inbound webhooks) |
| `login` | 60 per minute | IP prefix | `POST /api/auth/login`, before the account throttle |
| `microsoft_auth` | 30 per minute | IP prefix | `/api/auth/microsoft/start` and `/callback`: each start stores an OAuth state, each callback calls Microsoft's token endpoint |
| `google_auth` | 30 per minute | IP prefix | `/api/auth/google/start` and `/callback` (#124): the same as `microsoft_auth`, towards Google's token endpoint |
| `csp_report` | 60 per minute | IP prefix | `POST /api/csp-report` |
| `health` | 120 per minute | IP prefix | `GET /api/health` |
| `graph_webhook` | 1,200 per minute | IP prefix | `/api/webhooks/graph/…`, Microsoft Graph change notifications (#84): many mailboxes, few sender addresses |
| `inbound_form` | 30 per minute | endpoint | `POST /api/inbound/forms/{endpoint_id}`, counted once the signature verified (#123) |
| `inbound_form_ip` | 300 per minute | IP prefix | The same route, before the signature is checked (#123); nginx also limits it per IP (`crm_inbound`, 300 per minute, burst 60) and caps the body at 16 KB |
| `newsletter_signup_ip` | 300 per minute | IP prefix | `POST /api/public/newsletter/signup/{endpoint_id}`, before the signature is checked (#143); nginx also limits it per IP (`crm_inbound`) and caps the body at 8 KB |
| `newsletter_signup` | 30 per minute | endpoint | The same route, counted once the signature verified (#143) |
| `newsletter_signup_email` | 5 per hour | address (keyed hash) | The same route: a sixth signup for an address within the hour is stored as `rejected` and answered `202` like every other, so the limit reveals nothing (#143) |
| `api_default` | 600 per minute | user | Every authenticated `/api` request (the protected router) |
| `public_api` | 60 per minute | API key | Every `/api/v1` request of the public REST API, reads and writes (#135, #136, [public-api.md](../public-api.md)) |
| `public_api_daily` | 5,000 per day | API key | The same requests, per day |
| `public_api_ip` | 600 per minute | IP prefix | Every `/api/v1` request with a well-formed key, before the key is looked up, so made-up keys cannot load the database without limit |
| `mcp` | 120 per minute | User | Every tool call through the Claude connector (#391); the tool answers with an error naming the wait |
| `mcp_ip` | 1200 per minute | IP prefix | Every `/api/mcp` request before its token is looked up. Claude calls from Anthropic's cloud, so one prefix carries every member's connection |
| `mcp_oauth` | 300 per minute | IP prefix | The connector's OAuth endpoints (`/api/mcp/oauth/…`): authorize, token, revoke, metadata |
| `mcp_register` | 60 per hour | IP prefix | Client registration (`/api/mcp/oauth/register`), on top of `mcp_oauth`; unused registrations are deleted after a week |

## Checklist: endpoints that must use the limiter

Add `dependencies=[Depends(rate_limit("<bucket>"))]` (on `org_endpoint(...)` or the router) when building:

- [x] Invitation creation (#24): `invite_create`
- [x] Invitation lookup, registration and Microsoft join (#25): `invite_accept`
- [x] Password reset with a link (#25): `password_reset`
- [ ] View export, CSV/Excel (IMP): `export`
- [ ] Full organization export (IMP): `org_export`
- [x] GDPR export (#115): `gdpr_export`; GDPR erasure (#116): `gdpr_erasure`
- [x] Marketing suppression check (#138): `newsletter_suppression_check`
- [ ] Import upload and commit (IMP): `import` (creating a batch, #54; commit in #60)
- [ ] Graph draft creation (MAIL): `draft_create`
- [x] IMAP connection test and password update (#126): `imap_connect`
- [x] Admin consent link helper and Microsoft's admin consent redirect (#71): `public_default`
- [x] Microsoft Graph change notifications (#84): `graph_webhook`
- [x] Password login, Microsoft and Google sign-in, CSP reports and health: `login`, `microsoft_auth`, `google_auth`, `csp_report`, `health`
- [x] Public REST API (#135): `public_api` and `public_api_daily`, per key, checked in `crm.public_api.auth` once the key is known
- [x] Inkommande formulär (#123): `inbound_form_ip` on the router, `inbound_form` per endpoint in the handler (`check(..., key=endpoint_id)`)
- [x] Newsletter signups (#143): `newsletter_signup_ip` on the router, `newsletter_signup` per endpoint and `newsletter_signup_email` per address in the handler
- [ ] Public endpoints and inbound webhooks (later epics): `public_default`, or a bucket of their own added to `DEFAULTS` and this table

The PR template asks for this on every new export, import, draft or public endpoint.
