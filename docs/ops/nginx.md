# nginx and HTTP hardening

How the CRM is served and why each setting is there (#12, #103). Files: `deploy/nginx/crm.algamo.se.conf.tmpl` (the server block, rendered by `deploy/provision.sh`), `deploy/nginx/snippets/crm-security-headers.conf`, `deploy/nginx/conf.d/crm-http.conf` (http context) and `deploy/logrotate/crm-nginx`. The host's nginx also serves the co-hosted app: every CRM setting lives in the CRM server block or in a `crm`-prefixed include, never in the global `nginx.conf` or another site's file.

## TLS

TLS 1.2 and 1.3 with Mozilla's "intermediate" ciphers, session tickets off, HTTP → HTTPS 301. Certificates come from certbot (webroot, renewed by its timer). nginx picks the TLS protocols of the **default server** of a listen address before SNI is known, so if the co-hosted app's server block is the default on `:443`, its `ssl_protocols` apply to the handshake; check it allows nothing older than TLS 1.2.

## Headers

From the snippet, on every response (`always`), and repeated in every location that sets its own `add_header` (nginx drops inherited `add_header` there; a unit test enforces the include):

| Header | Value | Why |
|:--|:--|:--|
| Strict-Transport-Security | `max-age=63072000; includeSubDomains` | HTTPS only. `includeSubDomains` on `crm.algamo.se` covers only `*.crm.algamo.se`, never `algamo.se` or `crm-staging.algamo.se`; no `preload` (needs the apex) |
| X-Content-Type-Options | `nosniff` | No MIME sniffing |
| X-Frame-Options | `DENY` | No framing (also `frame-ancestors 'none'`) |
| Referrer-Policy | `strict-origin-when-cross-origin` | No paths or queries to other sites |
| Permissions-Policy | camera, microphone, geolocation, payment off | Features the CRM never uses |
| Cross-Origin-Opener-Policy / -Resource-Policy | `same-origin` | Isolation from other windows and sites |
| X-Robots-Tag | `noindex, nofollow` | Never in search engines (also `robots.txt`) |
| Content-Security-Policy | baseline from #12 (enforced) | Until the strict policy is enforced |
| Content-Security-Policy-Report-Only | the strict policy below | Rollout |

The API also sets `X-Content-Type-Options: nosniff` and `Cache-Control: no-store` on its JSON responses (`src/crm/security/headers.py`), so they hold even without nginx.

### Content-Security-Policy

```
default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:;
font-src 'self'; connect-src 'self'; worker-src 'self'; frame-src 'self';
frame-ancestors 'none'; form-action 'self' https://login.microsoftonline.com;
base-uri 'none'; object-src 'none'; upgrade-insecure-requests; report-uri /api/csp-report
```

- Static, no nonce: the Vite build emits no inline scripts. `npm run ci` fails if `dist/index.html` ever contains an inline `<script>` or `on…=` handler (`frontend/scripts/check-no-inline-scripts.mjs`).
- No `unsafe-eval` anywhere, and no `unsafe-inline` for scripts ever. If a library is proven to need inline `<style>` elements, `'unsafe-inline'` may be added to `style-src` only, with the reason here.
- `worker-src 'self'` is there up front for same-origin workers (import parsing, offline support).
- `form-action` allows Microsoft sign-in (#7).
- **Rollout:** the strict policy ships as `Content-Security-Policy-Report-Only` next to the enforced baseline for one week in production (internal users only at that point). Reports arrive at `POST /api/csp-report` and are logged as `csp violation` with only the directive and the blocked host (`journalctl --namespace=crm -u crm-api | grep "csp violation"`). Then rename the header in the snippet to `Content-Security-Policy`, remove the baseline line and redeploy.

### Email bodies (rule for the MAIL epic)

Synced HTML email bodies are rendered in `<iframe sandbox srcdoc="…">` with **no** `allow-scripts` and **no** `allow-same-origin`. A `srcdoc` iframe inherits the page's CSP, so `img-src 'self' data: blob:` blocks remote images and tracking pixels by default. Outlook web links open in a new tab with `rel="noopener noreferrer"` and are never framed, so `frame-src` stays `'self'`.

## Requests

| Setting | Where | Why |
|:--|:--|:--|
| `client_max_body_size 1m` | every `/api` location | Default |
| `client_max_body_size 25m` | `/api/imports/` only | Spreadsheet uploads |
| `proxy_read_timeout 60s` | every `/api` location | Default |
| `proxy_read_timeout 300s` | `/api/exports/`, `/api/gdpr/` | Streaming exports |
| `limit_req` (per IP, 429) | `/api/auth/login`, `/api/auth/microsoft/`, `/api/invitations/`, `/api/csp-report`, `/api/health` | Coarse flood limits for unauthenticated endpoints; generous (30/min with bursts) because a partner organization may share one NAT. Per-user and per-org limits are in the app (#109) |
| 404 | paths with a segment starting with `.`, and `*.map` | No hidden files or source maps. Exception: `^~ /.well-known/oauth-` is proxied to the app, the Claude connector's OAuth metadata (#391, [claude-connector.md](../integrations/claude-connector.md)) |
| Cache | `/assets/` `public, max-age=31536000, immutable`; `index.html` `no-cache` | Hashed assets forever, the shell always fresh |
| `server_tokens off` | both server blocks | No version in `Server` |
| Basic auth | staging only, everything but `/api/health` and the Claude connector's machine endpoints (`/.well-known/oauth-*`, `= /api/mcp`, `/api/mcp/oauth/`: Claude calls them from Anthropic's cloud; each needs a token or only describes the server) (template blocks `STAGING_BASIC_AUTH`, kept by `provision.sh crm-staging`, removed for production) | Staging has test login; [environments.md](environments.md#access-control-basic-auth) |

uvicorn trusts `X-Forwarded-*` only from `127.0.0.1` (`--forwarded-allow-ips=127.0.0.1`).

## CSRF

`src/crm/security/csrf.py` checks every `POST/PUT/PATCH/DELETE` under `/api`: `Origin` (or `Referer`) must be the origin of `APP_BASE_URL`, `Sec-Fetch-Site` (when sent) must be `same-origin`, and the custom header `X-CRM-Request: 1` must be present. The frontend's API client sends it on every request; there is no CORS configuration, so another site cannot send it without a preflight that fails. Failures: 403 `csrf_failed`, with the reason (never a header value) in the log. Exemptions are listed in `CSRF_EXEMPT`, each with the validation that replaces it; `CSRF_EXEMPT_PREFIXES` exempts the public REST API under `/api/v1/` (#135), which reads no cookie and authenticates every request with an API key in the `Authorization` header, and the website form endpoint `/api/inbound/forms/` (#123), where every request is HMAC-signed with the endpoint's secret. The session cookie is `HttpOnly`, `Secure`, `SameSite=Lax`, `Path=/` and `__Host-`-prefixed in production (tested). GET requests never change state (tested: no audit or history row).

## Logs

- Access log `/var/log/crm-nginx/<instance>.access.log` with `log_format crm_redacted`: address, time, method, **path without query string**, status, bytes, request and upstream time, request id. Never `$request`, `$request_uri`, `$args`, the referrer, cookies or authorization, so OAuth `code`/`state`, invite tokens and search terms never reach a file (checked in CI).
- Error log `/var/log/crm-nginx/<instance>.error.log` at level `error`. **Residual risk:** for some upstream errors nginx writes the full request line, query string included. Treat the error log as sensitive: mode 0640, rotated daily, kept 14 days (`/etc/logrotate.d/crm-nginx`). The CRM's own directory keeps Ubuntu's `/etc/logrotate.d/nginx` (which rotates `/var/log/nginx/*.log`) from touching the same files.

## Verification

- `nginx-config` CI job (`tests/nginx/run.sh`): the rendered server block in nginx 1.18 (Ubuntu 22.04's version) with a self-signed certificate and a stub upstream; `nginx -t`; every header on an HTML route, an asset and an `/api` route; asset and shell caching; 404 for source maps and hidden files; the HTTPS redirect; `?code=secret123&state=abc` never in the access log. A second block rendered as staging (#104) must answer 401 with a Basic challenge and the same headers on every path but `/api/health`, and pass the same header checks with credentials.
  The container runs on Docker's bridge network with 80 and 443 published on ports Docker picks, so a port already taken on the runner cannot fail the job (#318); only the test copy's `proxy_pass` is pointed at the bridge gateway, where the stub upstream listens.
- After every deploy `deploy/deploy.sh` runs `scripts/check_headers.py https://crm.algamo.se` (on staging with `--basic-auth-env STAGING_BASIC_AUTH`) and fails loudly if a header is missing or differs. Both CSP headers are compared in full, on `/`, `/api/health` and the first `/assets/` file the app shell loads.
