# Logging

The API (and later the worker) log one JSON object per line to stdout. On the server,
journald captures it in the CRM's own namespace, `journalctl --namespace=crm` (30-day retention, #106). Logs are for
debugging and operations; they are **not** the audit trail (that is the audit log, #18).

Logs must not contain personal data. The same rules hold if logs are ever shipped
elsewhere (which would also need an EU location, see [R6](hard-rules.md#r6-eu-only)).

## Format

```json
{"ts": "2026-11-30T19:24:02.305+00:00", "level": "INFO", "logger": "crm.access", "msg": "request",
 "request_id": "46c6fea6-8b50-418f-8272-352b754c5bcd", "method": "GET",
 "route": "/api/companies/{id}", "status": 200, "duration_ms": 3.1}
```

| Field | Meaning |
|:--|:--|
| `ts`, `level`, `logger`, `msg` | Always present. |
| `request_id`, `org_id`, `user_id` | From contextvars, set by the request middleware and auth. Opaque ids only, never names or emails. |
| `method`, `route`, `status`, `duration_ms` | Access line, one per request. `route` is the route **template**, never the raw path or query string. Unknown paths log as `<unmatched>`. |
| `job`, `job_id` | Background job name and arq job id, set by the worker for every line logged while a job runs (see [background jobs](background-jobs.md)). `org_id` is set too when the job is org-scoped. |
| `exc` | Scrubbed traceback for errors. |

`LOG_FORMAT=console` gives a readable single-line format; it is only allowed when
`APP_ENV=development`. `.env.example` uses it.

## What may be logged

- Opaque ids: request, organization, user, record ids (uuids).
- Route templates, HTTP methods, status codes, durations, counts, job names.
- Error types and messages that you have checked contain no personal data.

## What must never be logged

- Names, email addresses, phone numbers, addresses, organization numbers of people.
- Email subjects and bodies, notes, any free text a user typed.
- Passwords, tokens, cookies, `Authorization` headers, OAuth `code` and `state`.
- Query strings and request or response bodies.
- Environment values and settings.

## Safety nets

These catch mistakes; they are not permission to log personal data.

- **Key redaction:** values logged under the keys `email`, `emails`, `name`, `first_name`,
  `last_name`, `phone`, `body`, `subject`, `password`, `token`, `access_token`,
  `refresh_token`, `code`, `state`, `cookie` and `authorization` (also nested inside dicts)
  are replaced with `[redacted]`.
- **Email scrubbing:** email addresses in messages and tracebacks become `[email]`.
- **No query strings:** uvicorn's access log is disabled, and the `httpx`/`httpcore`
  loggers are limited to WARNING, because both would log full URLs.

Use it like this:

```python
import logging

log = logging.getLogger(__name__)
log.info("draft created", extra={"contact_id": str(contact_id)})  # good: opaque id
log.info("draft created", extra={"email": contact.email})  # bad: logged as [redacted]
```

## Errors and request ids

Every response carries an `X-Request-ID` header. The middleware accepts a well-formed id
from nginx (`$request_id`) or generates a uuid4. An unhandled error returns

```json
{"error": {"code": "internal_error", "request_id": "…"}}
```

with status 500 and no details, and logs the scrubbed traceback with the same id. The UI
shows it as "Felkod: <request id>" (#9). To find it on the server:

```bash
journalctl --namespace=crm -u crm-api -g <request_id>
```
