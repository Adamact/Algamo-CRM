"""Exports (#64): a list view as Excel or CSV, and the organization backup.

POST /api/o/{org_slug}/export/view     "Exportera": the view as xlsx or CSV (`export`)
POST /api/o/{org_slug}/export/backup   "Exportera all data": a zip (`records.export`)

Responses are attachments with `Cache-Control: no-store` and `X-Accel-Buffering: no`
(no proxy buffers personal data to disk); nothing is stored on the server. Every export
writes an audit entry in the transaction that read the data. Rate limits: `export` per
user, `org_export` per organization (crm.security.ratelimit).
"""

from datetime import date
from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from crm.audit.service import log_audit
from crm.export.backup import backup_filename, backup_stream, count_rows
from crm.export.serialize import Format, Labels, csv_lines
from crm.export.view_export import ViewQuery, column_widths, columns_for, export_view, filename
from crm.export.xlsx import write_xlsx
from crm.records.filters import Filter, FilterError
from crm.security.ratelimit import rate_limit
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import NO_RECORD_INPUT, org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["export"])

NO_STORE = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
MEDIA = {
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "csv_excel": "text/csv; charset=utf-8",
    "csv_utf8": "text/csv; charset=utf-8",
}

Short = Annotated[str, Field(max_length=200)]


class ViewColumn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(max_length=100)
    header: str = Field(max_length=200)


class ExportLabels(BaseModel):
    model_config = ConfigDict(extra="forbid")

    yes: str = Field("Ja", max_length=50)
    no: str = Field("Nej", max_length=50)
    currency: str = Field("valuta", max_length=50)
    deleted: str = Field("{name} (borttagen)", max_length=100)


class ViewExportBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entity_type: str = Field(max_length=63)
    format: Format = "xlsx"
    search: str | None = Field(None, max_length=200)
    filters: list[Filter] = Field(default_factory=list, max_length=20)
    sort: str | None = Field(None, max_length=200)
    columns: list[ViewColumn] = Field(min_length=1, max_length=200)
    # Per select column: value → the label the table shows.
    options: dict[str, dict[Short, Short]] = Field(default_factory=dict, max_length=200)
    # "Endast markerade rader": the selected ids; None exports the whole view.
    ids: list[UUID] | None = Field(None, max_length=20_000)
    # The sheet's name ("Företag") and the saved view's name for the file name.
    title: str = Field(max_length=100)
    view_name: str | None = Field(None, max_length=100)
    labels: ExportLabels = Field(default_factory=ExportLabels)


def _attachment(name: str) -> dict[str, str]:
    return {**NO_STORE, "Content-Disposition": f'attachment; filename="{name}"'}


@org_endpoint(
    router,
    "POST",
    "/export/view",
    permission="export",
    kind="list",
    isolation=NO_RECORD_INPUT,
    reason="exports the caller's own organization's list; the query filters on the "
    "organization, so ids in filters or the selection only match its own rows",
    dependencies=[Depends(rate_limit("export"))],
)
async def export_view_file(ctx: OrgContextDep, body: ViewExportBody) -> Response:
    if len(body.filters) > 20:
        raise FilterError("too_many")
    labels = Labels(**body.labels.model_dump())
    async with org_tx(ctx) as conn:
        columns = await columns_for(
            conn,
            ctx,
            body.entity_type,
            [(c.name, c.header) for c in body.columns],
            body.options,
        )
        result = await export_view(
            conn,
            ctx,
            ViewQuery(body.entity_type, body.search, body.filters, body.sort, body.ids),
            columns,
            labels,
            body.title,
        )
        # In the same transaction: no export without its audit row.
        await log_audit(
            conn,
            ctx,
            "records.exported",
            metadata={
                "row_count": len(result.rows),
                "format": body.format,
                "entity_type": body.entity_type,
                "selected_only": body.ids is not None,
            },
        )
    extension = "xlsx" if body.format == "xlsx" else "csv"
    name = filename(body.entity_type, body.view_name, date.today(), extension)
    headers = {**_attachment(name), "X-CRM-Export-Rows": str(len(result.rows))}
    if body.format == "xlsx":
        content = write_xlsx(
            result.title,
            result.header,
            result.rows,
            widths=column_widths(result.header, result.rows),
        )
        return Response(content, media_type=MEDIA["xlsx"], headers=headers)
    lines = csv_lines(result.header, result.rows, body.format)
    return StreamingResponse(
        (line.encode("utf-8") for line in lines), media_type=MEDIA[body.format], headers=headers
    )


@org_endpoint(
    router,
    "POST",
    "/export/backup",
    permission="records.export",
    kind="list",
    isolation=NO_RECORD_INPUT,
    reason="the caller's own organization's data; every table is filtered on the "
    "organization on top of RLS",
    dependencies=[Depends(rate_limit("org_export"))],
)
async def export_backup(ctx: OrgContextDep) -> StreamingResponse:
    async with org_tx(ctx) as conn:
        counts: dict[str, Any] = await count_rows(conn, ctx)
        await log_audit(conn, ctx, "export.backup", metadata={"row_counts": counts})
    return StreamingResponse(
        backup_stream(ctx, exporter_name=ctx.user.display_name),
        media_type="application/zip",
        headers=_attachment(backup_filename(ctx.org.slug, date.today())),
    )
