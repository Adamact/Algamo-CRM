"""Where a contact's data came from (#111), for the import (IMP) and the e-mail
auto-creation (MAIL) epics.

    await set_provenance(conn, org_id, contact_id, "import", "kunder_2024.xlsx (rad 14)")

`set_provenance` records the source and its detail and nothing else: it never resets
"Kontakta inte", never clears `objected_at` and never moves `collected_at`. For e-mail,
the detail is the mailbox context ("Inkorgen hos anna@…"), never message content.

`merge_privacy_fields(a, b)` gives the values a merged contact keeps (the IMP merge
service, #62): the earliest `collected_at`, the most restrictive "Kontakta inte" (and the
earliest objection), the first contact's legal basis unless it has none.
"""

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from crm.core.errors import ApiError
from crm.privacy import DATA_SOURCES
from crm.tenant.tx import Connection


async def set_provenance(
    conn: Connection, org_id: UUID, contact_id: UUID, source: str, detail: str | None
) -> bool:
    """Record the contact's data source; True if it changed. Runs in the caller's
    org-scoped transaction (a request or a `system_tx`)."""
    if source not in DATA_SOURCES:
        raise ValueError(f"unknown data source {source!r}")
    text = (detail or "").strip()[:500] or None
    cur = await conn.execute(
        "update people set data_source = %s, data_source_detail = %s"
        " where organization_id = %s and id = %s"
        " and (data_source, data_source_detail) is distinct from (%s, %s)",
        (source, text, org_id, contact_id, source, text),
    )
    if cur.rowcount == 0:
        exists = await conn.execute(
            "select 1 from people where organization_id = %s and id = %s", (org_id, contact_id)
        )
        if await exists.fetchone() is None:
            raise ApiError(404, "not_found")
    return cur.rowcount > 0


# The key under which the import (#60, #61) keeps a contact's provenance in its row's
# previous / applied values.
PROVENANCE = "provenance"


async def provenance_of(conn: Connection, org_id: UUID, contact_id: UUID) -> dict[str, Any]:
    """`{data_source, data_source_detail}` of the contact as it is now."""
    cur = await conn.execute(
        "select data_source, data_source_detail from people where organization_id = %s and id = %s",
        (org_id, contact_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return {"data_source": row["data_source"], "data_source_detail": row["data_source_detail"]}


async def restore_provenance(
    conn: Connection, org_id: UUID, contact_id: UUID, earlier: Mapping[str, Any]
) -> None:
    """Put back the provenance an import replaced ("Ångra import", #61): source and detail
    only, like `set_provenance`; the earlier source may be none."""
    source = earlier.get("data_source")
    if source is not None and source not in DATA_SOURCES:
        raise ValueError(f"unknown data source {source!r}")
    await conn.execute(
        "update people set data_source = %s, data_source_detail = %s"
        " where organization_id = %s and id = %s",
        (source, earlier.get("data_source_detail"), org_id, contact_id),
    )


def _earliest(a: Any, b: Any) -> Any:
    present = [v for v in (a, b) if v is not None]
    return min(present) if present else None


def merge_privacy_fields(a: Mapping[str, Any], b: Mapping[str, Any]) -> dict[str, Any]:
    """The privacy values the merged contact (kept record `a`) should have."""
    do_not_contact = bool(a.get("do_not_contact")) or bool(b.get("do_not_contact"))
    notes = [n for n in (a.get("objection_note"), b.get("objection_note")) if n]
    return {
        "collected_at": _earliest(a.get("collected_at"), b.get("collected_at")),
        "do_not_contact": do_not_contact,
        "objected_at": _earliest(a.get("objected_at"), b.get("objected_at")),
        "objection_note": "\n".join(dict.fromkeys(notes)) or None,
        "legal_basis": a.get("legal_basis") or b.get("legal_basis"),
        "privacy_info_provided_at": _earliest(
            a.get("privacy_info_provided_at"), b.get("privacy_info_provided_at")
        ),
    }
