"""Saved column mappings for recurring imports (#66): "Spara mappning…", the suggestion
"Den här filen liknar ”Mässlista”" and Inställningar → Sparade mappningar.

A template is the wizard's mapping keyed by header (see the browser's `applyTemplate.ts`
for its `mapping` JSON). Headers are compared folded, exactly like the browser's
`fold.ts` (`normalize_header`; both are checked against `fold_vectors.json`):
"Förnamn" and an ASCII export's "Fornamn" are the same column.

`suggest` offers the template whose fingerprint (SHA-256 of the sorted folded headers)
equals the file's, else the one with the largest share of its headers in the file, from
80 %. Create, rename, delete and restore write field history (the table's trigger) and
the audit log (`import_mapping.*`).
"""

import hashlib
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from typing import Any
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from crm.audit.service import log_audit
from crm.core.errors import ApiError
from crm.entities import soft_delete as trash
from crm.entities.registry import REGISTRY, EntityType, FieldSpec
from crm.tenant.context import OrgContext
from crm.tenant.scoped import fetch_one_scoped, insert_scoped, update_scoped
from crm.tenant.tx import Connection

ENTITY = "import_mapping"
TABLE = "import_mapping_templates"
SHAPES = ("companies", "contacts", "contacts_with_company", "deals_with_company_contact")
MAX_HEADERS = 500
# A file "looks like" a template when this share of the template's headers is present.
SUGGEST_SHARE = 0.8

IMPORT_MAPPING = REGISTRY.register(
    EntityType(
        entity_type=ENTITY,
        table=TABLE,
        label_key="entities.import_mapping",
        display_sql="name",
        href_template="/o/{org_slug}/settings/saved-mappings",
        fields={
            "name": FieldSpec("fields.import_mapping.name", "text"),
            "shape": FieldSpec("fields.import_mapping.shape", "select", SHAPES),
        },
        unique_constraints={"import_mapping_templates_name_key": ("name",)},
        soft_deletable=True,
    )
)

# fold.ts FOLD_TABLE: letters folded to ASCII. Not Unicode decomposition: "ß" is "ss",
# "æ" is "ae", and å/ä/ö stay letters of their own in Swedish collation.
FOLD_TABLE: Mapping[str, str] = {
    "å": "a",
    "ä": "a",
    "à": "a",
    "á": "a",
    "â": "a",
    "æ": "ae",
    "ö": "o",
    "ø": "o",
    "ó": "o",
    "ò": "o",
    "ô": "o",
    "é": "e",
    "è": "e",
    "ê": "e",
    "ë": "e",
    "ü": "u",
    "ú": "u",
    "í": "i",
    "ï": "i",
    "ç": "c",
    "ñ": "n",
    "ß": "ss",
}
_NOT_WORD = re.compile(r"[^a-z0-9]+")


def normalize_header(text: str) -> str:
    """fold.ts `normalizeHeader`: lower case, ASCII-folded, letters and digits, one space."""
    lower = unicodedata.normalize("NFC", text).lower()
    folded = "".join(FOLD_TABLE.get(char, char) for char in lower)
    return " ".join(_NOT_WORD.sub(" ", folded).split())


def fingerprint(headers: Iterable[str]) -> str:
    """SHA-256 (hex) of the sorted folded headers, one per line; empty headers skipped."""
    folded = sorted(h for h in (normalize_header(header) for header in headers) if h)
    return hashlib.sha256("\n".join(folded).encode()).hexdigest()


def coverage(template_headers: Sequence[str], file_headers: Iterable[str]) -> float:
    """The share of the template's (non-empty) headers that the file has."""
    wanted = {h for h in (normalize_header(header) for header in template_headers) if h}
    if not wanted:
        return 0.0
    present = {normalize_header(header) for header in file_headers}
    return len(wanted & present) / len(wanted)


# --- reading -------------------------------------------------------------------------------

_SUMMARY = (
    "t.id, t.name, t.shape, t.headers, t.created_at, t.updated_at, t.deleted_at,"
    " t.created_by_user_id, u.display_name as created_by_name"
)


def template_out(row: Mapping[str, Any], *, with_mapping: bool = False) -> dict[str, Any]:
    out = {
        "id": str(row["id"]),
        "name": row["name"],
        "shape": row["shape"],
        "headers": list(row["headers"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "deleted_at": row.get("deleted_at"),
        "created_by_name": row.get("created_by_name"),
    }
    if with_mapping:
        out["mapping"] = row["mapping"]
    return out


async def list_templates(
    conn: Connection, ctx: OrgContext, *, include_deleted: bool = False
) -> list[dict[str, Any]]:
    """Live templates by name; with `include_deleted`, deleted ones after them."""
    cur = await conn.execute(
        f"select {_SUMMARY} from import_mapping_templates t"  # noqa: S608 - fixed columns
        " left join users u on u.id = t.created_by_user_id"
        " where t.organization_id = %s and (%s or t.deleted_at is null)"
        " order by t.deleted_at is not null, t.name, t.id",
        (ctx.org.id, include_deleted),
    )
    return [template_out(row) for row in await cur.fetchall()]


async def live_template(conn: Connection, ctx: OrgContext, template_id: UUID) -> dict[str, Any]:
    row = await fetch_one_scoped(conn, ctx, TABLE, template_id)
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


async def suggest(
    conn: Connection, ctx: OrgContext, shape: str, headers: Sequence[str]
) -> dict[str, Any] | None:
    """The best template for a file with these headers, or None: an exact fingerprint
    first, then the largest share (at least 80 %) of the template's headers present.
    Ties go to the most recently changed template."""
    cur = await conn.execute(
        "select * from import_mapping_templates where organization_id = %s"
        " and shape = %s and deleted_at is null order by updated_at desc, id",
        (ctx.org.id, shape),
    )
    rows = [dict(row) for row in await cur.fetchall()]
    print_ = fingerprint(headers)
    best: tuple[float, dict[str, Any]] | None = None
    for row in rows:
        if row["header_fingerprint"] == print_:
            return {**template_out(row, with_mapping=True), "exact": True, "coverage": 1.0}
        share = coverage(row["headers"], headers)
        if share >= SUGGEST_SHARE and (best is None or share > best[0]):
            best = (share, row)
    if best is None:
        return None
    share, row = best
    return {**template_out(row, with_mapping=True), "exact": False, "coverage": share}


# --- writing -------------------------------------------------------------------------------


def _name(value: str) -> str:
    name = " ".join(value.split())
    if not 1 <= len(name) <= 100:
        raise ApiError(422, "invalid_name", details={"field": "name"})
    return name


def _check_mapping(mapping: Mapping[str, Any], headers: Sequence[str]) -> None:
    columns = mapping.get("columns")
    if mapping.get("version") != 1 or not isinstance(columns, list):
        raise ApiError(422, "invalid_mapping")
    if len(columns) != len(headers) or not all(
        isinstance(column, dict) and column.get("header") == header
        for column, header in zip(columns, headers, strict=True)
    ):
        raise ApiError(422, "invalid_mapping")
    for key in ("values", "owners"):
        if not isinstance(mapping.get(key, {}), dict):
            raise ApiError(422, "invalid_mapping")


async def _unique(conn: Connection, coroutine: Any) -> Any:
    try:
        async with conn.transaction():
            return await coroutine
    except psycopg.errors.UniqueViolation:
        raise ApiError(409, "mapping_name_taken", details={"field": "name"}) from None


async def create_template(
    conn: Connection,
    ctx: OrgContext,
    *,
    name: str,
    shape: str,
    headers: Sequence[str],
    mapping: Mapping[str, Any],
) -> dict[str, Any]:
    if shape not in SHAPES:
        raise ApiError(422, "invalid_shape")
    if not 1 <= len(headers) <= MAX_HEADERS:
        raise ApiError(422, "invalid_mapping")
    _check_mapping(mapping, headers)
    values = {
        "name": _name(name),
        "shape": shape,
        "headers": list(headers),
        "header_fingerprint": fingerprint(headers),
        "mapping": Jsonb(dict(mapping)),
    }
    row = dict(await _unique(conn, insert_scoped(conn, ctx, TABLE, values)))
    await log_audit(
        conn,
        ctx,
        "import_mapping.created",
        (ENTITY, row["id"]),
        {"template_id": str(row["id"]), "name": row["name"], "shape": shape},
    )
    return row


async def rename_template(
    conn: Connection, ctx: OrgContext, template_id: UUID, name: str
) -> dict[str, Any]:
    current = await live_template(conn, ctx, template_id)
    new = _name(name)
    if new == current["name"]:
        return current
    row = await _unique(conn, update_scoped(conn, ctx, TABLE, template_id, {"name": new}))
    if row is None:
        raise ApiError(404, "not_found")
    await log_audit(
        conn,
        ctx,
        "import_mapping.renamed",
        (ENTITY, template_id),
        {"template_id": str(template_id), "old": current["name"], "new": new},
    )
    return dict(row)


async def delete_template(conn: Connection, ctx: OrgContext, template_id: UUID) -> None:
    current = await live_template(conn, ctx, template_id)
    if not await trash.soft_delete(conn, ctx, ENTITY, [template_id]):
        raise ApiError(404, "not_found")
    await log_audit(
        conn,
        ctx,
        "import_mapping.deleted",
        (ENTITY, template_id),
        {"template_id": str(template_id), "name": current["name"]},
    )


async def restore_template(conn: Connection, ctx: OrgContext, template_id: UUID) -> dict[str, Any]:
    result = await trash.restore(conn, ctx, ENTITY, [template_id])
    if template_id not in result.restored:
        failure = result.failed.get(template_id)
        if failure is None:
            raise ApiError(404, "not_found")
        code = str(failure.get("code"))
        # "restore_conflict": a live template has the name now.
        raise ApiError(403 if code == "forbidden" else 409, code, details=failure)
    row = await live_template(conn, ctx, template_id)
    await log_audit(
        conn,
        ctx,
        "import_mapping.restored",
        (ENTITY, template_id),
        {"template_id": str(template_id), "name": row["name"]},
    )
    return row
