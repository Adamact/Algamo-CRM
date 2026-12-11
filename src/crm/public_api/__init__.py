"""The public REST API, version 1 (#135, writes #136): JSON, one organization per API key.

Mounted by crm.main at `/api/v1` as its own FastAPI application, so it has its own
OpenAPI document (`/api/v1/openapi.json`) and none of the session routes: no cookie,
no session, no CSRF header (a bearer key is never sent by a browser on its own). It
shares the main app's state (database pool, settings, rate limiter) and middleware
(request ids, access log, security headers).

- Keys: crm.public_api.keys (format, hash), crm.public_api.key_admin (Inställningar →
  API), crm.public_api.auth (resolving a request's key and organization).
- Endpoints: crm.public_api.read, crm.public_api.write (with crm.public_api.idempotency);
  shapes: crm.public_api.serializers.
- Scope: companies, people, deals, notes, tasks and quotes. Never email or mailboxes (R1),
  members, roles, settings, mail connections, tokens or other secrets.

Guide: docs/public-api.md.
"""

from fastapi import FastAPI
from starlette.datastructures import State

from crm import __version__
from crm.core.errors import install_error_handlers
from crm.public_api.read import build_router
from crm.public_api.write import build_write_router

MOUNT_PATH = "/api/v1"
API_VERSION = "1"

DESCRIPTION = """\
Access to an organization's CRM records with an API key.

Create a key in Älgamo CRM under **Inställningar → API** (owners and admins) and send it
as `Authorization: Bearer algcrm_<prefix>_<secret>`. The key decides the organization.
"Endast läsa" keys may read; "Läsa och skriva" keys may also create, change, move to the
Papperskorg and restore records (403 `insufficient_scope` otherwise).

* Lists are pages of at most 100, oldest change first; follow `next_cursor`.
  `updated_since` returns only records changed since then; `include_deleted=true` also
  returns records in the Papperskorg (with `deleted_at`).
* A record's `ETag` is its version: send it as `If-Match` with a PATCH or DELETE to get
  412 instead of overwriting a newer change.
* A POST may carry `Idempotency-Key`: a repeat within 24 hours returns the first response
  (`Idempotent-Replayed: true`) and changes nothing.
* Every write is in the record's history as "API: <key name>" and in the audit log.
  Records are never erased through the API: DELETE moves them to the Papperskorg.
* Rate limit per key: 60 requests a minute and 5,000 a day; over it: 429 with
  `Retry-After`.
* Errors: `{"error": {"code": "...", "request_id": "..."}}`.
* Breaking changes get a new version (`/api/v2`); fields may be added to v1.
"""


def create_public_api(state: State) -> FastAPI:
    """The /api/v1 application, sharing the main app's `state`."""
    api = FastAPI(
        title="Älgamo CRM API",
        version=API_VERSION,
        summary=f"Public REST API v{API_VERSION} (app {__version__})",
        description=DESCRIPTION,
        openapi_url="/openapi.json",
        # No Swagger UI or ReDoc: both load scripts from a CDN (no third-party scripts).
        docs_url=None,
        redoc_url=None,
    )
    api.state = state
    install_error_handlers(api)
    api.include_router(build_router())
    api.include_router(build_write_router())
    return api
