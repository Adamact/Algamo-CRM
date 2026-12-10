"""Export a list view (#64): exactly the rows, order and columns the user sees.

The client sends the view's state, including unsaved changes: search, filters, sort,
columns in order (and the headers and option labels it shows). The server rebuilds the
query with the record table's own `list_records` (#38), org-scoped, and pages through it
with its cursor, so filters, sort and soft-delete rules cannot differ from the table.
"""

import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any
from uuid import UUID

from crm.core.errors import ApiError
from crm.export.serialize import Cell, Column, Labels, headers, row_cells
from crm.records.filters import Filter
from crm.records.query import MAX_LIMIT, list_records, org_entity_for
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

MAX_ROWS = 20_000
# The list's object in file names: affarer_offert-skickad_2026-11-30.xlsx.
FILE_OBJECTS = {
    "company": "foretag",
    "person": "kontaktpersoner",
    "deal": "affarer",
    "sponsor_obligation": "motprestationer",
}


@dataclass(frozen=True)
class ViewQuery:
    entity_type: str
    search: str | None
    filters: Sequence[Filter]
    sort: str | None
    ids: Sequence[UUID] | None


@dataclass(frozen=True)
class ViewExport:
    header: list[str]
    rows: list[list[Cell]]
    title: str


def slug(text: str) -> str:
    """`Offert skickad` → `offert-skickad` (å, ä, ö → a, a, o)."""
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")[:60]


def filename(entity_type: str, view_name: str | None, today: date, extension: str) -> str:
    parts = [FILE_OBJECTS.get(entity_type, slug(entity_type))]
    if view_name and slug(view_name):
        parts.append(slug(view_name))
    parts.append(today.isoformat())
    return "_".join(parts) + "." + extension


async def columns_for(
    conn: Connection,
    ctx: OrgContext,
    entity_type: str,
    requested: Sequence[tuple[str, str]],
    options: Mapping[str, Mapping[str, str]],
) -> list[Column]:
    """The requested `(name, header)` columns, each a field of this organization's entity
    (custom fields included); an unknown name is a 422."""
    entity, _ = await org_entity_for(conn, ctx, entity_type)
    out: list[Column] = []
    seen: set[str] = set()
    for name, header in requested:
        spec = entity.fields.get(name)
        if spec is None or name == "custom_fields" or name in seen:
            raise ApiError(422, "invalid_export_column", details={"column": name})
        seen.add(name)
        out.append(Column(name, header or name, spec, dict(options.get(name, {}))))
    return out


async def export_view(
    conn: Connection,
    ctx: OrgContext,
    query: ViewQuery,
    columns: Sequence[Column],
    labels: Labels,
    title: str,
) -> ViewExport:
    """Every row of the view, in its order, as cells; more than 20 000 rows is a 422."""
    rows: list[list[Cell]] = []
    cursor: str | None = None
    while True:
        page = await list_records(
            conn,
            ctx,
            query.entity_type,
            search=query.search,
            filters=query.filters,
            sort=query.sort,
            cursor=cursor,
            limit=MAX_LIMIT,
            ids=query.ids,
        )
        if page.total_count > MAX_ROWS:
            raise ApiError(
                422, "export_too_many_rows", details={"rows": page.total_count, "max": MAX_ROWS}
            )
        rows += [row_cells(row, columns, labels) for row in page.rows]
        cursor = page.next_cursor
        if cursor is None:
            break
    return ViewExport(header=headers(columns, labels), rows=rows, title=title)


def column_widths(header: Sequence[str], rows: Sequence[Sequence[Any]]) -> list[int]:
    """Rough xlsx column widths from the header and the first 200 rows (10 to 60)."""
    widths = [len(h) for h in header]
    for row in rows[:200]:
        for i, cell in enumerate(row):
            if i < len(widths):
                widths[i] = max(widths[i], len(str(cell)) if cell is not None else 0)
    return [min(max(w + 2, 10), 60) for w in widths]
