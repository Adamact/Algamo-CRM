"""Newsletter signup endpoints (#143): one per website form, managed by admins.

Each has a signing secret (the same scheme as #123's forms: crm.inbound.signature), shown
once when the endpoint is created or the secret is renewed, stored encrypted with the
shared Fernet keyring (#108) and never returned again, logged or put in the history. "Skapa
ny hemlighet" keeps the old secret valid for 24 hours.

The consent text is what the form's checkbox says. Changing it bumps
`consent_text_version`: a form that still shows the previous text keeps working for that
version, and its consents store that text. The confirmation template is the ESP's (Brevo:
a template id) and the redirect URL the website's "Tack, kolla din inkorg" page (https).
"""

import secrets
import uuid
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from crm.audit.service import log_audit
from crm.core import clock
from crm.core.db import Database
from crm.core.errors import ApiError
from crm.entities.registry import REGISTRY, EntityType, FieldSpec
from crm.security.keyring import Keyring, register_encrypted_column
from crm.tenant.context import OrgContext
from crm.tenant.scoped import update_scoped
from crm.tenant.tx import Connection

TABLE = "newsletter_signup_endpoints"
ENTITY = "newsletter_signup_endpoint"
SECRET = register_encrypted_column(TABLE, "id", "secret_enc")
PREVIOUS_SECRET = register_encrypted_column(TABLE, "id", "previous_secret_enc")
SECRET_BYTES = 32
ROTATION_GRACE = timedelta(hours=24)
NAME_LIMIT = 100
TEXT_LIMIT = 2000
TEMPLATE_LIMIT = 64
URL_LIMIT = 500
# The public path the website's server posts to.
PATH = "/api/public/newsletter/signup/{id}"
DEFAULT_CONSENT_TEXT = (
    "Ja, jag vill få Älgamos nyhetsbrev om leverantörsfakturor och Attestro ungefär en gång"
    " i månaden. Du kan avregistrera dig när som helst via länken i varje utskick. Läs mer"
    " i vår integritetspolicy."
)


_F = "fields.newsletter_signup_endpoint"
REGISTRY.register(
    EntityType(
        entity_type=ENTITY,
        table=TABLE,
        label_key="entities.newsletter_signup_endpoint",
        display_sql="name",
        href_template="/o/{org_slug}/settings/newsletter-signup",
        fields={
            "name": FieldSpec(f"{_F}.name", "text"),
            "consent_text": FieldSpec(f"{_F}.consent_text", "text"),
            "consent_text_version": FieldSpec(f"{_F}.consent_text_version", "text"),
            "previous_consent_text": FieldSpec(f"{_F}.previous_consent_text", "text"),
            "doi_template_ref": FieldSpec(f"{_F}.doi_template_ref", "text"),
            "redirect_url": FieldSpec(f"{_F}.redirect_url", "text"),
            "is_active": FieldSpec(f"{_F}.is_active", "boolean"),
        },
        soft_deletable=True,
    )
)


def new_secret() -> str:
    return secrets.token_urlsafe(SECRET_BYTES)


def invalid(field: str, reason: str = "invalid") -> ApiError:
    return ApiError(422, "invalid_field", details={"field": field, "reason": reason})


def _text(field: str, value: Any, limit: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise invalid(field, "required")
    text = value.strip()
    if len(text) > limit:
        raise invalid(field, "too_long")
    return text


def _name(value: Any) -> str:
    return " ".join(_text("name", value, NAME_LIMIT).split())


def _template(value: Any) -> str:
    """Brevo's confirmation template is a numeric id."""
    text = _text("doi_template_ref", value, TEMPLATE_LIMIT)
    if not text.isascii() or not text.isdigit() or int(text) <= 0:
        raise invalid("doi_template_ref", "not_a_template_id")
    return text


def _redirect(value: Any) -> str:
    url = _text("redirect_url", value, URL_LIMIT)
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or any(c.isspace() for c in url):
        raise invalid("redirect_url", "https_required")
    return url


def _active(value: Any) -> bool:
    if not isinstance(value, bool):
        raise invalid("is_active")
    return value


_SELECT = (
    "select * from newsletter_signup_endpoints where organization_id = %s and id = %s"
    " and deleted_at is null"
)
_SELECT_FOR_UPDATE = _SELECT + " for update"


async def endpoint_org(db: Database, endpoint_id: UUID) -> UUID | None:
    """The organization of an active endpoint, before any organization context exists
    (`crm_newsletter_signup_endpoint_org`, a definer function that returns nothing else)."""
    async with db.transaction() as conn:
        cur = await conn.execute(
            "select crm_newsletter_signup_endpoint_org(%s) as org_id", (endpoint_id,)
        )
        row = await cur.fetchone()
    return row["org_id"] if row else None


async def get_endpoint(
    conn: Connection, org_id: UUID, endpoint_id: UUID, *, for_update: bool = False
) -> dict[str, Any] | None:
    cur = await conn.execute(_SELECT_FOR_UPDATE if for_update else _SELECT, (org_id, endpoint_id))
    row = await cur.fetchone()
    return dict(row) if row else None


async def list_endpoints(conn: Connection, org_id: UUID) -> list[dict[str, Any]]:
    cur = await conn.execute(
        "select * from newsletter_signup_endpoints where organization_id = %s"
        " and deleted_at is null order by name, id",
        (org_id,),
    )
    return [dict(row) for row in await cur.fetchall()]


async def create_endpoint(
    conn: Connection, ctx: OrgContext, keyring: Keyring, values: dict[str, Any]
) -> tuple[dict[str, Any], str]:
    """The new endpoint and its secret (the only time the secret leaves the server)."""
    endpoint_id = uuid.uuid4()
    secret = new_secret()
    consent_text = values.get("consent_text")
    cur = await conn.execute(
        "insert into newsletter_signup_endpoints (id, organization_id, name, secret_enc,"
        " consent_text, doi_template_ref, redirect_url, is_active, created_by_user_id,"
        " updated_by_user_id) values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) returning *",
        (
            endpoint_id,
            ctx.org.id,
            _name(values.get("name")),
            keyring.encrypt(secret, SECRET.bind(endpoint_id)),
            DEFAULT_CONSENT_TEXT
            if consent_text is None
            else _text("consent_text", consent_text, TEXT_LIMIT),
            _template(values.get("doi_template_ref")),
            _redirect(values.get("redirect_url")),
            _active(values.get("is_active", True)),
            ctx.user.id,
            ctx.user.id,
        ),
    )
    row = await cur.fetchone()
    assert row is not None  # noqa: S101 - insert ... returning
    await log_audit(
        conn,
        ctx,
        "newsletter.signup_endpoint_created",
        target=(ENTITY, endpoint_id),
        metadata={"endpoint_id": str(endpoint_id)},
    )
    return dict(row), secret


async def update_endpoint(
    conn: Connection, ctx: OrgContext, endpoint_id: UUID, values: dict[str, Any]
) -> dict[str, Any]:
    current = await get_endpoint(conn, ctx.org.id, endpoint_id, for_update=True)
    if current is None:
        raise ApiError(404, "not_found")
    patch: dict[str, Any] = {}
    if "name" in values:
        patch["name"] = _name(values["name"])
    if "doi_template_ref" in values:
        patch["doi_template_ref"] = _template(values["doi_template_ref"])
    if "redirect_url" in values:
        patch["redirect_url"] = _redirect(values["redirect_url"])
    if "is_active" in values:
        patch["is_active"] = _active(values["is_active"])
    if "consent_text" in values:
        text = _text("consent_text", values["consent_text"], TEXT_LIMIT)
        if text != current["consent_text"]:
            # Old consents keep their snapshot; forms still on the old text keep working.
            patch["consent_text"] = text
            patch["consent_text_version"] = current["consent_text_version"] + 1
            patch["previous_consent_text"] = current["consent_text"]
    changed = sorted(k for k, v in patch.items() if current.get(k) != v)
    if not changed:
        return current
    row = await update_scoped(conn, ctx, TABLE, endpoint_id, {k: patch[k] for k in changed})
    if row is None:
        raise ApiError(404, "not_found")
    await log_audit(
        conn,
        ctx,
        "newsletter.signup_endpoint_updated",
        target=(ENTITY, endpoint_id),
        metadata={"endpoint_id": str(endpoint_id), "fields": changed},
    )
    return dict(row)


async def rotate_secret(
    conn: Connection, ctx: OrgContext, keyring: Keyring, endpoint_id: UUID
) -> tuple[dict[str, Any], str]:
    """A new secret; the current one stays valid for 24 hours (an older one ends now)."""
    current = await get_endpoint(conn, ctx.org.id, endpoint_id, for_update=True)
    if current is None:
        raise ApiError(404, "not_found")
    old = keyring.decrypt(current["secret_enc"], SECRET.bind(endpoint_id))
    secret = new_secret()
    expires = clock.now() + ROTATION_GRACE
    cur = await conn.execute(
        "update newsletter_signup_endpoints set secret_enc = %s, previous_secret_enc = %s,"
        " previous_secret_expires_at = %s, updated_by_user_id = %s"
        " where organization_id = %s and id = %s returning *",
        (
            keyring.encrypt(secret, SECRET.bind(endpoint_id)),
            keyring.encrypt(old, PREVIOUS_SECRET.bind(endpoint_id)),
            expires,
            ctx.user.id,
            ctx.org.id,
            endpoint_id,
        ),
    )
    row = await cur.fetchone()
    assert row is not None  # noqa: S101 - locked above
    await log_audit(
        conn,
        ctx,
        "newsletter.signup_secret_rotated",
        target=(ENTITY, endpoint_id),
        metadata={"endpoint_id": str(endpoint_id), "previous_valid_until": expires.isoformat()},
    )
    return dict(row), secret


def valid_secrets(endpoint: dict[str, Any], keyring: Keyring, now: datetime) -> list[str]:
    """The secrets a request may be signed with right now."""
    endpoint_id = endpoint["id"]
    found = [keyring.decrypt(endpoint["secret_enc"], SECRET.bind(endpoint_id))]
    expires = endpoint.get("previous_secret_expires_at")
    if endpoint.get("previous_secret_enc") and expires is not None and now < expires:
        found.append(
            keyring.decrypt(endpoint["previous_secret_enc"], PREVIOUS_SECRET.bind(endpoint_id))
        )
    return found


def consent_text_for(endpoint: dict[str, Any], version: int) -> str | None:
    """The checkbox text of `version`: the current one, or the previous one while forms
    still show it. None for any other version."""
    if version == endpoint["consent_text_version"]:
        return str(endpoint["consent_text"])
    if version == endpoint["consent_text_version"] - 1 and endpoint["previous_consent_text"]:
        return str(endpoint["previous_consent_text"])
    return None


async def erase_signup_data(
    conn: Connection, org_id: UUID, person_ids: list[UUID], hashes: list[str]
) -> int:
    """GDPR erasure hook (#116): the signup log keeps its rows (time, status), but loses
    the contact, the address hash and any payload not yet processed. How many rows."""
    cur = await conn.execute(
        "update newsletter_signups set person_id = null, created_person = false,"
        " email_hash = null, payload_enc = null"
        " where organization_id = %s and (person_id = any(%s) or email_hash = any(%s))",
        (org_id, person_ids, hashes),
    )
    return cur.rowcount


def url_for(base_url: str, endpoint_id: UUID) -> str:
    return base_url.rstrip("/") + PATH.format(id=endpoint_id)


def present(row: dict[str, Any], base_url: str) -> dict[str, Any]:
    """What the settings page shows: never a secret."""
    expires = row["previous_secret_expires_at"]
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "url": url_for(base_url, row["id"]),
        "consent_text": row["consent_text"],
        "consent_text_version": row["consent_text_version"],
        "doi_template_ref": row["doi_template_ref"],
        "redirect_url": row["redirect_url"],
        "is_active": row["is_active"],
        "previous_secret_valid_until": (
            expires.isoformat() if expires is not None and expires > clock.now() else None
        ),
        "created_at": row["created_at"].isoformat(),
        "updated_at": row["updated_at"].isoformat(),
    }
