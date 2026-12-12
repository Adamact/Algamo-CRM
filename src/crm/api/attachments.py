"""The quote's PDF (#122): upload, list, download, "Ta bort" and "Återställ".

    POST   /api/o/{slug}/quotes/{quote_id}/attachments?file_name=…   body: the PDF itself
    GET    /api/o/{slug}/quotes/{quote_id}/attachments[?include_deleted=true]
    GET    /api/o/{slug}/attachments/{attachment_id}                 the decrypted file
    DELETE /api/o/{slug}/attachments/{attachment_id}                 soft delete
    POST   /api/o/{slug}/attachments/{attachment_id}/restore

The upload body is the file (`Content-Type: application/pdf`), not a multipart form: no
form parser, and the 10 MB cap is enforced while reading (nginx allows 11 MB on this route
only). The download is `Content-Disposition: attachment` with the original name as
RFC 6266/5987 `filename*` (å, ä and ö kept), `Cache-Control: no-store`, and nosniff.
"""

import unicodedata
from typing import Annotated, Any
from urllib.parse import quote
from uuid import UUID

from fastapi import Depends, Query, Request, Response

from crm.attachments import service
from crm.auth.deps import get_settings_dep
from crm.core.config import Settings
from crm.core.errors import ApiError
from crm.security.ratelimit import rate_limit
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import org_endpoint
from crm.tenant.routing import org_router
from crm.tenant.tx import org_tx

router = org_router(tags=["attachments"])

SettingsDep = Annotated[Settings, Depends(get_settings_dep)]


def other_org_quote(f: Any) -> dict[str, Any]:
    """Isolation fixture (#20): A's caller names organization B's quote."""
    return {"path": {"quote_id": f.b.quote.id}}


def other_org_attachment(f: Any) -> dict[str, Any]:
    return {"path": {"attachment_id": f.b.attachment.id}}


async def _body(request: Request) -> bytes:
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > service.MAX_BYTES:
        raise ApiError(413, "attachment_invalid")
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > service.MAX_BYTES:
            raise ApiError(413, "attachment_invalid")
    return bytes(body)


async def _listing(ctx: OrgContextDep, quote_id: UUID, include_deleted: bool) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        rows = await service.list_for_quote(conn, ctx, quote_id, include_deleted=include_deleted)
        current = await service.current_pdf(conn, ctx.org.id, quote_id)
    current_id = current["id"] if current else None
    return {"attachments": [service.present(ctx, row, current_id) for row in rows]}


@org_endpoint(
    router, "POST", "/quotes/{quote_id}/attachments", permission="records.write", kind="write",
    isolation=other_org_quote, dependencies=[Depends(rate_limit("attachment_upload"))],
)  # fmt: skip
async def upload_attachment(
    ctx: OrgContextDep,
    settings: SettingsDep,
    request: Request,
    response: Response,
    quote_id: UUID,
    file_name: Annotated[str | None, Query(max_length=1000)] = None,
) -> dict[str, Any]:
    """ "Ladda upp PDF". 201 with the new version; 200 and `created: false` when the file
    is the current version already ("Filen är redan uppladdad")."""
    content = await _body(request)
    row, created = await service.upload(ctx, settings, quote_id, file_name, content)
    response.status_code = 201 if created else 200
    listing = await _listing(ctx, quote_id, include_deleted=False)
    return {"created": created, "attachment_id": str(row["id"]), **listing}


@org_endpoint(
    router, "GET", "/quotes/{quote_id}/attachments", permission="records.read", kind="read",
    isolation=other_org_quote,
)  # fmt: skip
async def list_attachments(
    ctx: OrgContextDep, quote_id: UUID, include_deleted: bool = False
) -> dict[str, Any]:
    return await _listing(ctx, quote_id, include_deleted)


def content_disposition(file_name: str) -> str:
    """`attachment` with an ASCII fallback name and the real one as RFC 5987 `filename*`."""
    fallback = unicodedata.normalize("NFKD", file_name).encode("ascii", "ignore").decode()
    fallback = "".join(ch for ch in fallback if ch.isprintable() and ch not in r'"\;') or "fil.pdf"
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(file_name, safe='')}"


@org_endpoint(
    router, "GET", "/attachments/{attachment_id}", permission="records.read", kind="read",
    isolation=other_org_attachment,
)  # fmt: skip
async def download_attachment(
    ctx: OrgContextDep, settings: SettingsDep, attachment_id: UUID
) -> Response:
    async with org_tx(ctx) as conn:
        row = await service.get_attachment(conn, ctx, attachment_id)
    content = await service.read_content(settings, row)
    return Response(
        content=content,
        media_type=service.CONTENT_TYPE,
        headers={
            "Content-Disposition": content_disposition(row["file_name"]),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@org_endpoint(
    router, "DELETE", "/attachments/{attachment_id}", permission="records.delete",
    kind="write", isolation=other_org_attachment,
)  # fmt: skip
async def delete_attachment(ctx: OrgContextDep, attachment_id: UUID) -> Response:
    async with org_tx(ctx) as conn:
        await service.delete(conn, ctx, attachment_id)
    return Response(status_code=204)


@org_endpoint(
    router, "POST", "/attachments/{attachment_id}/restore", permission="records.restore_own",
    kind="write", isolation=other_org_attachment,
)  # fmt: skip
async def restore_attachment(ctx: OrgContextDep, attachment_id: UUID) -> dict[str, Any]:
    async with org_tx(ctx) as conn:
        row = await service.restore(conn, ctx, attachment_id)
    return await _listing(ctx, row["target_id"], include_deleted=True)
