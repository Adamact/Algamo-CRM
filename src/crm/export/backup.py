"""The organization backup (#64): a zip with one CSV per table, streamed as it is built.

    async for chunk in backup_stream(ctx, exporter_name="Anna Berg"):
        ...  # the response body

- `README.txt` (Swedish and English), `manifest.json` (row counts per file, who and
  when), one CSV per registered exporter (`crm.export.registry`), `members.csv` (name,
  email, role; never authentication data) and `custom_fields.json` (definitions).
- Soft-deleted and merged rows are included with `deleted_at` and `merged_into_id`.
- Each table is read through a server-side cursor in batches of 1 000 rows inside one
  org-scoped transaction, filtered on `organization_id` on top of RLS, and each batch is
  compressed and handed to the response at once: memory stays flat and nothing is
  written to disk.
- CSV: UTF-8 with BOM and `;` (Swedish Excel), text escaped against formulas
  (`crm.common.csv_safe`), numbers with a decimal point, timestamps ISO 8601, jsonb and
  arrays as JSON.
"""

import csv
import io
import json
import zipfile
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from psycopg import sql
from psycopg.rows import dict_row

from crm import __version__
from crm.common.csv_safe import BOM, safe_cell
from crm.export.registry import BACKUP_EXPORTERS, DENY, BackupExporter
from crm.export.zipstream import ZipSink
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection, org_tx

SCHEMA_VERSION = 1
BATCH_ROWS = 1000
MEMBERS_FILE = "members.csv"
MEMBER_COLUMNS = ("name", "email", "role", "title", "status", "joined_at", "access_until")
CUSTOM_FIELDS_FILE = "custom_fields.json"


def backup_filename(org_slug: str, today: date) -> str:
    return f"{org_slug}_backup_{today.isoformat()}.zip"


def backup_text(value: Any) -> str:
    """A database value as backup CSV text."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | Decimal):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, dict | list):
        return safe_cell(json.dumps(value, ensure_ascii=False, default=str))
    if isinstance(value, bytes | memoryview):
        return ""  # binary columns (hashes) are denied; never dump raw bytes
    return safe_cell(str(value))


class _Lines:
    """CSV lines for one file: `;`, CRLF, a BOM before the header."""

    def __init__(self) -> None:
        self._buffer = io.StringIO()
        self._writer = csv.writer(self._buffer, delimiter=";", lineterminator="\r\n")

    def line(self, cells: Sequence[str], *, bom: bool = False) -> bytes:
        self._writer.writerow(cells)
        text = self._buffer.getvalue()
        self._buffer.seek(0)
        self._buffer.truncate()
        return ((BOM if bom else "") + text).encode("utf-8")


async def table_columns(conn: Connection, table: str) -> list[str]:
    cur = await conn.execute(
        "select column_name from information_schema.columns"
        " where table_schema = current_schema() and table_name = %s order by ordinal_position",
        (table,),
    )
    return [row["column_name"] for row in await cur.fetchall()]


async def _custom_keys(conn: Connection, org_id: UUID, object_type: str) -> list[str]:
    cur = await conn.execute(
        "select key from custom_field_definitions where organization_id = %s"
        " and object_type = %s order by position, key",
        (org_id, object_type),
    )
    return [row["key"] for row in await cur.fetchall()]


async def plan(
    conn: Connection, ctx: OrgContext, exporter: BackupExporter
) -> tuple[list[str], list[str]]:
    """The exporter's `(table columns, header)`: allowed columns, custom fields expanded."""
    columns = exporter.allowed(await table_columns(conn, exporter.table))
    header = list(columns)
    if exporter.custom_object_type and "custom_fields" in columns:
        columns.remove("custom_fields")
        header = [
            *columns,
            *(
                f"cf_{key}"
                for key in await _custom_keys(conn, ctx.org.id, exporter.custom_object_type)
                if not DENY.search(key)
            ),
        ]
    return columns, header


async def count_rows(conn: Connection, ctx: OrgContext) -> dict[str, int]:
    """Rows per file, for the audit entry written before the stream starts."""
    counts: dict[str, int] = {}
    for exporter in BACKUP_EXPORTERS.values():
        cur = await conn.execute(
            sql.SQL("select count(*) as n from {} where {} = %s").format(
                sql.Identifier(exporter.table), sql.Identifier(exporter.org_column)
            ),
            (ctx.org.id,),
        )
        row = await cur.fetchone()
        counts[exporter.file] = int(row["n"]) if row else 0
    cur = await conn.execute(
        "select count(*) as n from memberships where organization_id = %s", (ctx.org.id,)
    )
    row = await cur.fetchone()
    counts[MEMBERS_FILE] = int(row["n"]) if row else 0
    return counts


def readme(organization_name: str) -> str:
    files = [(e.file, *e.describe) for e in BACKUP_EXPORTERS.values()] + [
        (MEMBERS_FILE, "Medlemmar: namn, e-post, roll", "Members: name, email, role"),
        (CUSTOM_FIELDS_FILE, "Egna fält: definitioner", "Custom field definitions"),
        ("manifest.json", "Antal rader per fil, vem och när", "Row counts, who and when"),
    ]
    sv = "\n".join(f"  {name}: {swedish}" for name, swedish, _ in files)
    en = "\n".join(f"  {name}: {english}" for name, _, english in files)
    return (
        f"Säkerhetskopia av {organization_name} från Älgamo CRM\n\n"
        "En CSV-fil per tabell (UTF-8, semikolon). Poster i papperskorgen finns med:\n"
        "deleted_at är satt, och merged_into_id visar vilken post en sammanslagen post\n"
        "gick upp i. Egna fält är kolumner som börjar med cf_. Tider är UTC (ISO 8601).\n"
        "Filen innehåller personuppgifter: förvara den säkert.\n\n"
        f"{sv}\n\n"
        f"Backup of {organization_name} from Älgamo CRM\n\n"
        "One CSV file per table (UTF-8, semicolon). Records in the trash are included:\n"
        "deleted_at is set, and merged_into_id names the record a merged record went into.\n"
        "Custom fields are the columns starting with cf_. Times are UTC (ISO 8601).\n"
        "The file contains personal data: store it securely.\n\n"
        f"{en}\n"
    )


async def _table(
    conn: Connection,
    ctx: OrgContext,
    exporter: BackupExporter,
    archive: zipfile.ZipFile,
    sink: ZipSink,
) -> AsyncIterator[bytes | int]:
    """Write one CSV member; yields compressed chunks, then the row count (an int)."""
    columns, header = await plan(conn, ctx, exporter)
    custom = header[len(columns) :]
    selected = [*columns, *(["custom_fields"] if custom else [])]
    order = ["id"] if "id" in columns else columns[:2]
    query = sql.SQL("select {} from {} where {} = %s order by {}").format(
        sql.SQL(", ").join(sql.Identifier(c) for c in selected),
        sql.Identifier(exporter.table),
        sql.Identifier(exporter.org_column),
        sql.SQL(", ").join(sql.Identifier(c) for c in order),
    )
    lines = _Lines()
    count = 0
    with archive.open(exporter.file, "w", force_zip64=True) as member:
        member.write(lines.line(header, bom=True))
        async with conn.cursor(name=f"backup_{exporter.table}", row_factory=dict_row) as cur:
            await cur.execute(query, (ctx.org.id,))
            while rows := await cur.fetchmany(BATCH_ROWS):
                for row in rows:
                    values = [backup_text(row[c]) for c in columns]
                    stored = row.get("custom_fields") or {} if custom else {}
                    values += [backup_text(stored.get(name[3:])) for name in custom]
                    member.write(lines.line(values))
                count += len(rows)
                yield sink.drain()
    yield count


async def _members(conn: Connection, ctx: OrgContext, archive: zipfile.ZipFile) -> int:
    cur = await conn.execute(
        "select u.display_name as name, u.email, m.role, m.title, m.status, m.joined_at,"
        " m.access_until from memberships m join users u on u.id = m.user_id"
        " where m.organization_id = %s order by m.joined_at, m.id",
        (ctx.org.id,),
    )
    rows = await cur.fetchall()
    lines = _Lines()
    with archive.open(MEMBERS_FILE, "w") as member:
        member.write(lines.line(list(MEMBER_COLUMNS), bom=True))
        for row in rows:
            member.write(lines.line([backup_text(row[c]) for c in MEMBER_COLUMNS]))
    return len(rows)


async def _custom_fields(conn: Connection, ctx: OrgContext, archive: zipfile.ZipFile) -> int:
    columns = [
        c for c in await table_columns(conn, "custom_field_definitions") if not DENY.search(c)
    ]
    cur = await conn.execute(
        sql.SQL(
            "select {} from custom_field_definitions where organization_id = %s"
            " order by object_type, position, key"
        ).format(sql.SQL(", ").join(sql.Identifier(c) for c in columns)),
        (ctx.org.id,),
    )
    rows = await cur.fetchall()
    archive.writestr(
        CUSTOM_FIELDS_FILE,
        json.dumps({"definitions": rows}, ensure_ascii=False, indent=2, default=str),
    )
    return len(rows)


async def backup_stream(ctx: OrgContext, *, exporter_name: str) -> AsyncIterator[bytes]:
    """The archive's bytes, in chunks, read in one org-scoped transaction."""
    sink = ZipSink()
    counts: dict[str, int] = {}
    async with org_tx(ctx, audit=False) as conn:
        with zipfile.ZipFile(sink, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("README.txt", readme(ctx.org.name))
            yield sink.drain()
            for exporter in BACKUP_EXPORTERS.values():
                async for item in _table(conn, ctx, exporter, archive, sink):
                    if isinstance(item, int):
                        counts[exporter.file] = item
                    elif item:
                        yield item
            counts[MEMBERS_FILE] = await _members(conn, ctx, archive)
            counts[CUSTOM_FIELDS_FILE] = await _custom_fields(conn, ctx, archive)
            manifest = {
                "schema_version": SCHEMA_VERSION,
                "exported_at": datetime.now(UTC).isoformat(),
                "organization_id": str(ctx.org.id),
                "organization_name": ctx.org.name,
                "exported_by": {"user_id": str(ctx.user.id), "name": exporter_name},
                "app_version": __version__,
                "files": counts,
            }
            archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        yield sink.drain()
