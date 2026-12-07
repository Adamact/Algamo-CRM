"""A contact's privacy fields (#111): legal basis, data source, "Informerad om
behandlingen" and "Kontakta inte".

- Any member who can edit records may set "Kontakta inte"; `objected_at` is set then if
  it is empty, and never cleared afterwards.
- Only an org admin (`org.settings.update`) may clear it, and only with an
  `objection_note` saying why (400 `objection_note_required`; 403 for members).
- Every change goes through the people table's history trigger (who, when, old → new).
"""

from collections.abc import Mapping
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID

from crm.auth.permissions import can, forbidden
from crm.core import clock
from crm.core.errors import ApiError
from crm.follow_ups.hooks import contact_marked_do_not_contact
from crm.privacy import DATA_SOURCES, LEGAL_BASES
from crm.privacy.activity import touch_contact_activity
from crm.tenant.context import OrgContext
from crm.tenant.scoped import update_scoped
from crm.tenant.tx import Connection

FIELDS = (
    "legal_basis",
    "legal_basis_note",
    "data_source",
    "data_source_detail",
    "privacy_info_provided_at",
    "do_not_contact",
    "objection_note",
)
_LIMITS = {"legal_basis_note": 2000, "data_source_detail": 500, "objection_note": 2000}


def invalid(name: str, reason: str = "invalid") -> ApiError:
    return ApiError(422, "invalid_field", details={"field": name, "reason": reason})


def _text(name: str, value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise invalid(name)
    text = value.strip()
    if len(text) > _LIMITS[name]:
        raise invalid(name, "too_long")
    return text or None


def _moment(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value
    try:
        if isinstance(value, str) and len(value) == 10:
            return datetime.combine(date.fromisoformat(value), datetime.min.time(), UTC)
        return datetime.fromisoformat(str(value))
    except ValueError:
        raise invalid("privacy_info_provided_at") from None


async def update_contact_privacy(
    conn: Connection, ctx: OrgContext, person_id: UUID, values: Mapping[str, Any]
) -> dict[str, Any]:
    """Apply the sent privacy fields to a live contact of this organization."""
    unknown = set(values) - set(FIELDS)
    if unknown:
        raise invalid(sorted(unknown)[0], "unknown")
    cur = await conn.execute(
        "select * from people where organization_id = %s and id = %s and deleted_at is null"
        " for update",
        (ctx.org.id, person_id),
    )
    current = await cur.fetchone()
    if current is None:
        raise ApiError(404, "not_found")
    await touch_contact_activity(conn, ctx.org.id, person_id)
    changes: dict[str, Any] = {}
    if "legal_basis" in values:
        if values["legal_basis"] not in LEGAL_BASES:
            raise invalid("legal_basis")
        changes["legal_basis"] = values["legal_basis"]
    if "data_source" in values:
        if values["data_source"] not in DATA_SOURCES:
            raise invalid("data_source")
        changes["data_source"] = values["data_source"]
    for name in ("legal_basis_note", "data_source_detail", "objection_note"):
        if name in values:
            changes[name] = _text(name, values[name])
    if "privacy_info_provided_at" in values:
        changes["privacy_info_provided_at"] = _moment(values["privacy_info_provided_at"])
    if "do_not_contact" in values:
        wanted = values["do_not_contact"]
        if not isinstance(wanted, bool):
            raise invalid("do_not_contact")
        if wanted and not current["do_not_contact"]:
            changes["do_not_contact"] = True
            if current["objected_at"] is None:
                changes["objected_at"] = clock.now()
        elif not wanted and current["do_not_contact"]:
            if not can(ctx, "org.settings.update"):
                raise forbidden()
            note = changes.get("objection_note", current["objection_note"])
            if not values.get("objection_note") or not note:
                raise ApiError(400, "objection_note_required")
            changes["do_not_contact"] = False
    changes = {k: v for k, v in changes.items() if current[k] != v}
    if not changes:
        return dict(current)
    row = await update_scoped(conn, ctx, "people", person_id, changes)
    assert row is not None  # noqa: S101 - locked above
    if changes.get("do_not_contact") is True:
        await contact_marked_do_not_contact(conn, ctx.org.id, person_id, ctx.user.id)
    return dict(row)
