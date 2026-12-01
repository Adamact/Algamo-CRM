"""Admin consent for locked-down Microsoft 365 tenants (#71).

Universities and other strict tenants do not let users consent to Mail.ReadWrite: the
user sees "Need admin approval". The CRM never sends email (R1), so it cannot ask IT
itself. It prepares a link and a message that the member passes on:

- `consent_reason` reads the AADSTS number of Microsoft's error in the connect callback;
- `admin_consent_url` builds the tenant's admin consent URL with exactly the scopes of
  `MICROSOFT_MAIL_SCOPES` plus `profile` (one grant covers sign-in and mail);
- the `state` of that URL is HMAC-signed (`crm.auth.oauth_state`) and valid for 14 days.
  It is not tied to a browser or a database row: the administrator who opens the link is
  usually not a CRM user. Started inside an organization it names the organization, the
  requesting member and the `mail_tenant_consents` row; from the public page it names
  nothing.

Microsoft's redirect to the callback carries no proof (no code to redeem), so a `granted`
row is a hint for the banner "IT har godkänt Älgamo CRM", never an authorization:
connecting a mailbox still goes through Microsoft's own consent check.
"""

import re
import secrets
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Final, Literal
from urllib.parse import quote, urlencode
from uuid import UUID

from crm.audit.service import log_audit_as
from crm.auth.oauth_state import StateInvalid, decode_state, encode_state
from crm.core import clock
from crm.core.config import Settings
from crm.core.errors import ApiError
from crm.core.logging import request_id_var
from crm.entities.registry import REGISTRY, EntityType, FieldSpec
from crm.mail.scopes import MICROSOFT_MAIL_SCOPES, build_scope_param
from crm.tenant.tx import Connection

CALLBACK_PATH = "/api/mail/microsoft/admin-consent/callback"
LOGIN_HOST = "https://login.microsoftonline.com"
STATE_PURPOSE = "admin_consent"
STATE_LIFETIME = timedelta(days=14)
# Who the callback acts as: it runs without a session (audit metadata `actor`).
SYSTEM_ACTOR = "system:admin-consent"

# One grant for sign-in (#7) and mail (#69). `profile` is the only sign-in scope that the
# mail scopes do not already contain.
ADMIN_CONSENT_SCOPES: Final[tuple[str, ...]] = (*MICROSOFT_MAIL_SCOPES, "profile")

ConsentReason = Literal[
    "consent_required", "admin_approval_required", "request_sent", "not_assigned"
]

# AADSTS number -> why the user was stopped (the page picks its Swedish text from this).
AADSTS_REASONS: Final[dict[str, ConsentReason]] = {
    "65001": "consent_required",
    "90094": "admin_approval_required",
    "90095": "request_sent",
    "50105": "not_assigned",
}
REASONS: Final[frozenset[str]] = frozenset(AADSTS_REASONS.values())

_AADSTS = re.compile(r"AADSTS(\d{5,7})")
_GUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_DOMAIN = re.compile(r"^(?=.{4,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")

# Personal Microsoft accounts have no administrator: they never enter this flow.
CONSUMER_TENANT_ID = "9188040d-6c67-4c5b-b112-36a304b66dad"
CONSUMER_DOMAINS: Final[frozenset[str]] = frozenset(
    {
        "outlook.com",
        "outlook.se",
        "hotmail.com",
        "hotmail.se",
        "live.com",
        "live.se",
        "msn.com",
        "passport.com",
    }
)


def consent_reason(error: str | None, description: str | None) -> ConsentReason | None:
    """Why Microsoft refused, when the cause is missing admin consent; else None. Only the
    AADSTS number is read: the description is never shown or logged."""
    for number in _AADSTS.findall(description or ""):
        reason = AADSTS_REASONS.get(number)
        if reason is not None:
            return reason
    if error == "consent_required":
        return "consent_required"
    return None


def normalize_domain(value: str) -> str:
    """A tenant domain as typed by a member (`Student.Universitet.SE `), lower-cased.
    Raises ApiError 422 `invalid_domain`, or `personal_account` for outlook.com and
    the like."""
    domain = value.strip().lower().rstrip(".")
    if "@" in domain:  # a pasted address: the part after the last @
        domain = domain.rsplit("@", 1)[1]
    if not _DOMAIN.fullmatch(domain):
        raise ApiError(422, "invalid_domain")
    if domain in CONSUMER_DOMAINS:
        raise ApiError(422, "personal_account")
    return domain


def is_tenant_id(value: str) -> bool:
    return bool(_GUID.fullmatch(value.strip().lower()))


def callback_uri(settings: Settings) -> str:
    return settings.app_base_url.rstrip("/") + CALLBACK_PATH


def admin_consent_url(settings: Settings, tenant: str | None, state: str) -> str:
    """`https://login.microsoftonline.com/{tenant}/v2.0/adminconsent?...`. `tenant` is a
    tenant id or a domain; None means `organizations` (the administrator's own tenant).
    The scopes pass `build_scope_param`, which refuses send scopes and `.default` (R1)."""
    if not settings.microsoft_client_id:
        raise ApiError(503, "not_configured")
    if tenant is not None and not (is_tenant_id(tenant) or _DOMAIN.fullmatch(tenant)):
        raise ApiError(422, "invalid_domain")
    if tenant == CONSUMER_TENANT_ID:
        raise ApiError(422, "personal_account")
    query = {
        "client_id": settings.microsoft_client_id,
        "scope": build_scope_param(ADMIN_CONSENT_SCOPES),
        "redirect_uri": callback_uri(settings),
        "state": state,
    }
    segment = quote(tenant or "organizations", safe="")
    return f"{LOGIN_HOST}/{segment}/v2.0/adminconsent?{urlencode(query)}"


@dataclass(frozen=True)
class ConsentState:
    """The verified state of an admin consent link. Public links carry no organization."""

    organization_id: UUID | None = None
    requested_by_user_id: UUID | None = None
    consent_id: UUID | None = None
    tenant_id: str | None = None
    domain: str | None = None


def sign_state(settings: Settings, content: ConsentState | None = None) -> str:
    content = content or ConsentState()
    payload: dict[str, object] = {
        "n": secrets.token_urlsafe(12),
        "p": STATE_PURPOSE,
        "iat": int(clock.now().timestamp()),
    }
    for key, value in (
        ("o", content.organization_id),
        ("u", content.requested_by_user_id),
        ("c", content.consent_id),
        ("t", content.tenant_id),
        ("d", content.domain),
    ):
        if value is not None:
            payload[key] = str(value)
    return encode_state(settings, payload)


def _uuid(value: object) -> UUID | None:
    if not isinstance(value, str):
        return None
    try:
        return UUID(value)
    except ValueError:
        raise StateInvalid("malformed") from None


def verify_state(settings: Settings, state: str) -> ConsentState:
    """The state's content, or StateInvalid (forged, another purpose, older than 14 days)."""
    payload = decode_state(settings, state)
    if payload.get("p") != STATE_PURPOSE:
        raise StateInvalid("purpose")
    issued = payload.get("iat")
    if not isinstance(issued, int):
        raise StateInvalid("malformed")
    age = clock.now().timestamp() - issued
    if age < -60 or age > STATE_LIFETIME.total_seconds():
        raise StateInvalid("expired")
    tenant_id = payload.get("t")
    domain = payload.get("d")
    return ConsentState(
        organization_id=_uuid(payload.get("o")),
        requested_by_user_id=_uuid(payload.get("u")),
        consent_id=_uuid(payload.get("c")),
        tenant_id=tenant_id if isinstance(tenant_id, str) else None,
        domain=domain if isinstance(domain, str) else None,
    )


# --- mail_tenant_consents: the transaction carries the organization (RLS) -----------------

ENTITY = "mail_tenant_consent"
STATUSES = ("requested", "granted", "denied")

REGISTRY.register(
    EntityType(
        entity_type=ENTITY,
        table="mail_tenant_consents",
        label_key="entities.mail_tenant_consent",
        display_sql="coalesce(tenant_domain, provider_tenant_id)",
        href_template="/o/{org_slug}/settings/email/admin-consent",
        fields={
            "status": FieldSpec("fields.mail_tenant_consent.status", "select", STATUSES),
            "tenant_domain": FieldSpec("fields.mail_tenant_consent.tenant_domain", "text"),
        },
    )
)

_COLUMNS = (
    "id, organization_id, provider, provider_tenant_id, tenant_domain, status,"
    " requested_by_user_id, granted_at, created_at, updated_at"
)


def _metadata(row: dict[str, Any], **extra: str) -> dict[str, Any]:
    return {
        "provider": row["provider"],
        "provider_tenant_id": row["provider_tenant_id"],
        "tenant_domain": row["tenant_domain"],
        **extra,
    }


async def request_consent(
    conn: Connection,
    *,
    organization_id: UUID,
    user_id: UUID,
    tenant_id: str | None,
    domain: str | None,
) -> dict[str, Any]:
    """The organization's consent row for this tenant (or, with the tenant unknown, this
    domain): created as `requested` with the audit row `mail_tenant_consent.requested`,
    or the existing one. A `denied` row is requested again."""
    if tenant_id is None and domain is None:
        raise ApiError(422, "invalid_domain")
    if tenant_id is not None:
        cur = await conn.execute(
            f"select {_COLUMNS} from mail_tenant_consents"  # noqa: S608 - fixed column list
            " where organization_id = %s and provider = 'microsoft'"
            " and provider_tenant_id = %s and deleted_at is null for update",
            (organization_id, tenant_id),
        )
    else:
        cur = await conn.execute(
            f"select {_COLUMNS} from mail_tenant_consents"  # noqa: S608 - fixed column list
            " where organization_id = %s and provider = 'microsoft' and tenant_domain = %s"
            " and deleted_at is null order by (provider_tenant_id is null) desc, created_at"
            " limit 1 for update",
            (organization_id, domain),
        )
    row = await cur.fetchone()
    if row is not None and row["status"] != "denied":
        return row
    if row is not None:
        cur = await conn.execute(
            "update mail_tenant_consents set status = 'requested',"  # noqa: S608
            " requested_by_user_id = %s, updated_by_user_id = %s"
            f" where id = %s returning {_COLUMNS}",
            (user_id, user_id, row["id"]),
        )
    else:
        cur = await conn.execute(
            "insert into mail_tenant_consents"  # noqa: S608 - fixed column list
            " (organization_id, provider, provider_tenant_id, tenant_domain,"
            "  requested_by_user_id, created_by_user_id, updated_by_user_id)"
            f" values (%s, 'microsoft', %s, %s, %s, %s, %s) returning {_COLUMNS}",
            (organization_id, tenant_id, domain, user_id, user_id, user_id),
        )
    row = await cur.fetchone()
    assert row is not None  # noqa: S101 - insert/update ... returning
    await log_audit_as(
        conn,
        organization_id=organization_id,
        actor_user_id=user_id,
        actor_type="user",
        request_id=request_id_var.get(),
        action="mail_tenant_consent.requested",
        target=(ENTITY, row["id"]),
        metadata=_metadata(row),
    )
    return row


async def record_outcome(
    conn: Connection, content: ConsentState, *, granted: bool, tenant_id: str | None
) -> bool:
    """Store Microsoft's answer on the row the state names; False when there is none (a
    public link, or a row deleted since). The transaction carries `app.org_id` from the
    verified state and the system actor. Repeating the callback changes nothing."""
    if content.organization_id is None or content.consent_id is None:
        return False
    cur = await conn.execute(
        f"select {_COLUMNS} from mail_tenant_consents"  # noqa: S608 - fixed column list
        " where id = %s and organization_id = %s and deleted_at is null for update",
        (content.consent_id, content.organization_id),
    )
    row = await cur.fetchone()
    if row is None:
        return False
    status = "granted" if granted else "denied"
    if row["status"] == "granted" or row["status"] == status:
        return True  # idempotent; a later refusal does not withdraw a recorded approval
    known = row["provider_tenant_id"] or tenant_id
    if granted and known and row["provider_tenant_id"] is None:
        # Another row of this organization may already hold the tenant id (requested once
        # by domain, once by account): that one gets the approval and this one is retired.
        cur = await conn.execute(
            "select id from mail_tenant_consents where organization_id = %s"
            " and provider = 'microsoft' and provider_tenant_id = %s and deleted_at is null"
            " and id <> %s for update",
            (content.organization_id, known, row["id"]),
        )
        twin = await cur.fetchone()
        if twin is not None:
            await conn.execute(
                "update mail_tenant_consents set deleted_at = now() where id = %s", (row["id"],)
            )
            row = {**row, "id": twin["id"]}
    cur = await conn.execute(
        "update mail_tenant_consents set status = %s,"  # noqa: S608 - fixed column list
        " provider_tenant_id = coalesce(provider_tenant_id, %s),"
        " granted_at = case when %s then now() else granted_at end"
        f" where id = %s and status <> 'granted' returning {_COLUMNS}",
        (status, known if granted else None, granted, row["id"]),
    )
    updated = await cur.fetchone()
    if updated is not None and granted:
        await log_audit_as(
            conn,
            organization_id=content.organization_id,
            actor_user_id=None,
            actor_type="system",
            request_id=request_id_var.get(),
            action="mail_tenant_consent.granted",
            target=(ENTITY, updated["id"]),
            metadata=_metadata(updated, actor=SYSTEM_ACTOR),
        )
    return True


async def list_consents(conn: Connection, organization_id: UUID) -> list[dict[str, Any]]:
    cur = await conn.execute(
        f"select {_COLUMNS} from mail_tenant_consents"  # noqa: S608 - fixed column list
        " where organization_id = %s and deleted_at is null order by created_at",
        (organization_id,),
    )
    return await cur.fetchall()


def shows_banner(
    consents: list[dict[str, Any]], account: dict[str, Any] | None, user_id: UUID
) -> bool:
    """The banner that IT has approved the app: for a member whose mailbox waits
    for consent on a tenant this organization has an approval for, and for the member who
    asked IT and has no mailbox connected yet."""
    granted = [c for c in consents if c["status"] == "granted"]
    if not granted:
        return False
    if account is None:
        return any(c["requested_by_user_id"] == user_id for c in granted)
    if account["status"] != "consent_required":
        return False
    tenant = account["provider_tenant_id"]
    return any(tenant is not None and c["provider_tenant_id"] == tenant for c in granted)
