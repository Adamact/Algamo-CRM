# Public REST API (v1)

A small REST API for integrations: pulling CRM data into reporting, a partner organization's website reading its sponsors (#135), or a script keeping records up to date, such as Attestro usage figures on a Företag or a sponsorship marked as delivered (#136). Requests are made with an **organization's API key**, never a user's login. Webhooks are #137.

Code: `src/crm/public_api/` (sub-application, keys, auth, resources, serializers, `write.py`, `idempotency.py`, `etags.py`), `src/crm/api/settings_api_keys.py` (Inställningar → API), `migrations/0061_api_keys.sql`, `migrations/0067_api_idempotency.sql`.

## API keys

- Created in **Inställningar → API** (`/o/{slug}/settings/api`) by owners and admins (`api_keys.manage`; everyone else gets 403). Fields: Namn, Behörighet ("Endast läsa" or "Läsa och skriva"), Giltig till (optional; the key works through that day in the organization's time zone).
- Format `algcrm_<prefix>_<secret>`: an 8-character base62 prefix, unique across organizations and shown in the list, and 32 random bytes (`secrets`) in base62, always 43 characters.
- The key is shown **once**, in the response that creates it (`Cache-Control: no-store`). Only `key_hash`, the SHA-256 of the whole key, is stored: with 256 bits of entropy a fast hash is enough. The key never appears in history, the audit log or logs (the log scrubber and gitleaks both know its shape).
- Keys belong to the organization, not the person. A key keeps working when its creator leaves; the list then says "Skapad av {namn} (har lämnat)" and admins see the banner "Granska nycklar skapade av personer som har lämnat eller inte längre är administratörer". The banner also appears when the creator is still a member but no longer an owner or admin (`created_by.can_manage_keys` false): the key keeps rights their role has lost.
- Revocation ("Återkalla") is immediate: the next request gets 401. Expired keys get 401 too. Revoked keys stay listed.
- Creation, renames and revocation are field history (`record_events`, entity type `api_key`; the hash and `last_used_at` are excluded) and audit rows `api_key.created`, `api_key.renamed`, `api_key.revoked` with the actor, the time, the prefix and the scopes.
- `last_used_at` ("Senast använd") is written at most once a minute and is not history. Touching it does not move `updated_at`.
- At most 50 active keys per organization (409 `too_many_api_keys`).
- "Endast läsa" (`read`) keys may only read; "Läsa och skriva" (`read`, `write`) keys may also write ([Writes](#writes)). A read key gets 403 `insufficient_scope` on every write.

Settings endpoints (session, CSRF and `api_keys.manage` like every org endpoint):

| Method | Path | |
|:--|:--|:--|
| GET | `/api/o/{slug}/settings/api-keys` | list, `review_departed` |
| POST | `/api/o/{slug}/settings/api-keys` | `{name, access: "read" \| "read_write", valid_until?}` → `{api_key, key}` |
| PATCH | `/api/o/{slug}/settings/api-keys/{key_id}` | `{name}` |
| POST | `/api/o/{slug}/settings/api-keys/{key_id}/revoke` | |

## Requests

```
GET /api/v1/companies?limit=100&updated_since=2026-12-01T00:00:00Z
Authorization: Bearer algcrm_<prefix>_<secret>
```

1. The prefix finds the key through `crm_lookup_api_key(prefix)`, a `SECURITY DEFINER` function that returns only the id, organization, hash, scopes, expiry and revocation (a deleted key or an archived organization counts as revoked). This is the only look across organizations (`unsafe_cross_org`, allowed in `crm/public_api/auth.py` only).
2. The hash is compared with `hmac.compare_digest`; an unknown prefix is compared against a dummy hash.
3. The request counts against the key's rate limit.
4. Everything else runs in `integration_tx(db, org_id)`: `app.org_id` is the key's organization, `actor_type = integration`, `source = api`, and `crm_app` has no BYPASSRLS. Row-level security applies exactly as for a member, and every query also filters by `organization_id`. The organization never comes from the request.

The API is a separate FastAPI application mounted at `/api/v1`. It shares the main app's database pool, settings, rate limiter and middleware (request ids, access log, security headers), but has no session routes: a cookie is ignored, and the CSRF check does not apply (`CSRF_EXEMPT_PREFIXES`): a browser never adds an `Authorization` header by itself.

## Endpoints

For each of `companies`, `people`, `deals`, `notes`, `tasks` and `quotes`:

| Path | |
|:--|:--|
| `GET /api/v1/{resource}` | a page: `{"data": [...], "next_cursor": "..." \| null}` |
| `GET /api/v1/{resource}/{id}` | `{"data": {...}}` |
| `GET /api/v1/{resource}/{id}/history` | field history, oldest first, paged the same way |

- `limit` 1–100 (default 50), `cursor` (the previous page's `next_cursor`), `updated_since` (ISO 8601; no zone means UTC), `include_deleted=true` (records in the Papperskorg, with `deleted_at`; also for a single record and its history).
- Lists are ordered by `(updated_at, id)`, oldest change first. A record that changes while a client pages through moves to the end and is read again, so syncing with `updated_since` and following `next_cursor` misses nothing.
- Another organization's id gets 404, exactly like an unknown id.
- The shapes are the Pydantic models in `crm.public_api.serializers`, built from the domain services' own `present` functions. Owners and assignees are `{id, name}` only.
- `GET /api/v1/openapi.json`: the OpenAPI 3.1 document, generated by FastAPI from the models, served without a key. There is no Swagger UI or ReDoc page: both load scripts from a CDN.

- A single record carries its version as `ETag` (see [Versions](#versions-etag-and-if-match)).
- A history entry's `actor` is `{type, user, name}`: `user` for a member, `name` ("API: {nyckelnamn}") for a change made with an API key.

## Writes

With a "Läsa och skriva" key (#136), for each of `companies`, `people`, `deals`, `notes`, `tasks` and `quotes`:

| Method and path | | Success |
|:--|:--|:--|
| `POST /api/v1/{resource}` | create; `Idempotency-Key` | 201, `Location`, `ETag`, `{"data": {...}}` |
| `PATCH /api/v1/{resource}/{id}` | change the fields in the body; `null` clears a field; `If-Match` | 200, `ETag`, `{"data": {...}}` |
| `DELETE /api/v1/{resource}/{id}` | move to the Papperskorg (soft delete); `If-Match` | 204 |
| `POST /api/v1/{resource}/{id}/restore` | restore from the Papperskorg; `Idempotency-Key` | 200, `ETag`, `{"data": {...}}` |

- **The app's own rules.** Bodies are the app's field models (`CompanyValues`, `PersonValues`, `DealValues`, the note and task fields) with unknown fields refused (422 `validation_error`), so an `organization_id` can never be set. Every write runs the same domain services as a form in the app (`crm.kunder.*`): the same validation, likely duplicates (409 `duplicate_candidates` with the candidates; send their ids as `acknowledged_duplicate_ids` to create anyway), the personnummer guard on org.nr (`confirm_personal_number`), deal stages and their hooks (a won stage sets `closed_at`), task assignment notifications and custom fields (`custom_fields`). People get their addresses on create (`emails`); notes take `text` (plain, one paragraph per line) or `body` (a ProseMirror document); notes and tasks need at least one `links` entry `{entity_type, record_id}`.
- **Nobody is "the caller".** A key is no person: records made through the API have no creator, and no owner or assignee unless the body names one (`owner_user_id`, `assignee_user_id`: an active member who can edit records, else 422).
- **References.** Every id in a body (a `company_id`, a contact, a pipeline or stage, an owner, a link) must be this organization's: another organization's id gets 422, exactly like an unknown one, and is never linked. Another organization's record in the path gets 404.
- **No hard delete.** DELETE is the Papperskorg's soft delete; nothing is ever erased through the API, and restoring a record that is not in the Papperskorg returns it unchanged (a retry is harmless). A key may restore any record in the Papperskorg (`records.restore_any`).
- **History and audit.** Every write is in field history with `actor_type = integration`, `source = api`, `actor_user_id` null and the key in `source_ref` (its id) and `source_detail` (`api_key_name`, `api_key_prefix`): the record timeline and the audit log show "API: {nyckelnamn}". The request's `http.request` audit row is written in the write's own transaction, with `actor_type = integration`, the record as `target_type`/`target_id` and `metadata.api_key = {id, prefix, name, created_by_user_id}` (never the key). Refused and failed writes get the same row from the audit middleware, in the key's organization.
- **Offboarding.** An organization being offboarded (#118) is read-only: writes get 409 `org_offboarding`, as in the app.
- **Never.** No email, mailbox or draft endpoints (R1), and nothing about members, roles, settings, mail connections, tokens or other secrets.

### Quotes

A quote (Offert, #119) is created on a live deal of the organization that has a company (`deal_id`; otherwise 422 `deal_without_company`). Unset fields come from the tier, then the deal, exactly as in the app; `quote_number`, `company_id`, `sent_at`, `decided_at` and `supersedes_quote_id` are never set by a client (422).

Its status changes only through the app's status actions (`crm.kunder.quote_workflow`, #121). `status` in a body is the status to move to:

| `status` | the app's action | |
|:--|:--|:--|
| `sent` (also on create) | Skicka | moves the deal forward to "Offert skickad" through `sync_deal_stage_from_quote`, recorded with the history source `quote`; never backwards, never to won or lost. With `valid_until`, the new "Giltig till" (required to re-send an expired quote) |
| `accepted` | Accepterad | the deal stays where it is: won stays a person's decision |
| `rejected` | Avvisad | needs `decision_reason` |
| `withdrawn` | Återkallad | |

The same status as now changes nothing (a retry). Any other move, or `draft` / `expired`, is 409 `illegal_transition` or 422; `expired` is the daily job's. Every move writes the `quote.status_changed` audit row with `actor_type = integration`. "Sent" records that the quote went out: nothing is ever sent from the CRM (R1), and "Ny version" and the mail draft are not in the API.

### Versions: ETag and If-Match

A record's version is its `updated_at` in microseconds, sent as a strong `ETag` by `GET /api/v1/{resource}/{id}` and by every write. Send it back as `If-Match` with a PATCH or DELETE: if the record has changed since, the answer is 412 `precondition_failed` (with the current `ETag`) and nothing is written. `If-Match: *` matches any version. Without `If-Match` the write goes ahead (last write wins), and history shows both writes. The record is locked while it is written, so two writes never interleave.

### Idempotency-Key

A `POST` (create or restore) may carry `Idempotency-Key`: 1 to 255 visible ASCII characters of the client's choosing, e.g. a UUID. Within 24 hours, per API key:

- the same key with the same request (method, path and JSON body) returns the first response again, with `Idempotent-Replayed: true`, and changes nothing;
- the same key with a different request gets 422 `idempotency_key_reused`;
- a malformed key gets 422 `invalid_idempotency_key`.

The key is stored in `api_idempotency_keys` (FORCE RLS; organization, API key, key, a SHA-256 of the request, the response status and body) in the same transaction as the write, so a write that fails stores nothing and a retry runs again. A concurrent request with the same key waits for the first and then gets its response. Another API key, or another organization, never sees the key. Rows older than 24 hours are deleted daily by `api_housekeeping` ([background-jobs.md](background-jobs.md)); an expired key is a new request.

## What the API never touches

Never in the API (R1 and the issues' scope): email messages, mailboxes or drafts, members, roles, settings, mail connections, tokens or other secrets. `tests/unit/test_public_api_contract.py` fails on a route outside the six resources, on a write route without the write-key check or outside the four writes per resource, on SQL that deletes a record or an import of erasure, merge or offboarding code, on a response field that looks like a secret, and on an import of mail code (or of an app module other than the four field-model modules) in `crm.public_api`.

## Errors and limits

Errors use the API's usual body, with English codes: `{"error": {"code": "...", "request_id": "..."}}`.

| Status | Code | |
|:--|:--|:--|
| 401 | `api_key_required`, `invalid_api_key`, `api_key_revoked`, `api_key_expired` | with `WWW-Authenticate: Bearer` |
| 403 | `insufficient_scope` | a write with an "Endast läsa" key |
| 404 | `not_found` | unknown id, or another organization's |
| 405 | `method_not_allowed` | a method the path does not have |
| 409 | `duplicate_candidates`, `org_number_taken`, `email_taken`, `org_offboarding`, … | writes: the app's own conflicts |
| 412 | `precondition_failed` | `If-Match` names an older version; with the current `ETag` |
| 422 | `validation_error` (`errors`: `loc`, `type`), `invalid_field` (`field`, `reason`), `invalid_cursor`, `invalid_idempotency_key`, `idempotency_key_reused` | |
| 429 | `rate_limited` | `Retry-After` and `retry_after` |

Rate limits per key ([rate-limits.md](security/rate-limits.md)): `public_api` 60 a minute and `public_api_daily` 5,000 a day, reads and writes together, both counted in the CRM's Redis like every other bucket and overridable with `RATE_LIMITS`.

## Versioning

v1 may gain endpoints and fields. Renaming or removing a field, or changing its meaning, needs `/api/v2`.
