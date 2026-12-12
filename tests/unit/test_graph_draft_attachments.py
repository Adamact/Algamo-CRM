"""Attaching the quote's PDF to an Outlook draft (#122) against a mocked Graph: inline under
3 MB, an upload session in sequential chunks above, draft deletion, and never a send call
(R1). The PDFs are generated here (R2)."""

import base64
import json
import secrets
from typing import Any

import httpx
import pytest

from crm.core.config import get_settings
from crm.mail.graph.client import GraphError
from crm.mail.graph.provider import (
    INLINE_ATTACHMENT_LIMIT,
    UPLOAD_CHUNK_BYTES,
    GraphMailProvider,
)
from crm.mail.provider import CreatedDraft, DraftAttachment, ProviderContext
from crm.mail.scopes import MICROSOFT_MAIL_SCOPES

CTX = ProviderContext(mail_account_id="acc-1", access_token="fiktiv-access")  # noqa: S106
DRAFT = CreatedDraft(provider_message_id="AAMk-utkast/1")
UPLOAD_URL = "https://outlook.office.com/api/v2.0/Users('x')/AttachmentSessions('s')?authtoken=t"


def _pdf(size: int) -> DraftAttachment:
    content = b"%PDF-1.7\n" + secrets.token_bytes(size - 9)
    return DraftAttachment("Offert Åkeri AB.pdf", "application/pdf", content)


def _provider(handle: Any) -> GraphMailProvider:
    async def no_sleep(_seconds: float) -> None:
        return None

    return GraphMailProvider(get_settings(), transport=httpx.MockTransport(handle), sleep=no_sleep)


def _no_send(requests: list[httpx.Request]) -> None:
    for request in requests:
        segments = {s.lower() for s in request.url.path.split("/")}
        assert not segments & {"send", "sendmail", "reply", "replyall", "forward"}


async def test_a_small_pdf_is_attached_inline() -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(201, json={"id": "att-1"})

    attachment = _pdf(1024 * 1024)
    await _provider(handle).add_attachments(CTX, DRAFT, [attachment])

    [request] = seen
    assert request.method == "POST"
    assert request.url.raw_path.decode() == "/v1.0/me/messages/AAMk-utkast%2F1/attachments"
    body = json.loads(request.content)
    assert body["@odata.type"] == "#microsoft.graph.fileAttachment"
    assert (body["name"], body["contentType"]) == ("Offert Åkeri AB.pdf", "application/pdf")
    assert base64.b64decode(body["contentBytes"]) == attachment.content
    assert request.headers["authorization"] == "Bearer fiktiv-access"
    _no_send(seen)


async def test_a_large_pdf_goes_through_an_upload_session_in_chunks() -> None:
    seen: list[httpx.Request] = []
    attachment = _pdf(5 * 1024 * 1024)
    total = len(attachment.content)
    assert total >= INLINE_ATTACHMENT_LIMIT

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/createUploadSession"):
            return httpx.Response(200, json={"uploadUrl": UPLOAD_URL})
        end = int(request.headers["content-range"].split("-")[1].split("/")[0])
        return httpx.Response(201 if end == total - 1 else 200, json={})

    await _provider(handle).add_attachments(CTX, DRAFT, [attachment])

    session, *puts = seen
    assert session.url.raw_path.decode().endswith(
        "/me/messages/AAMk-utkast%2F1/attachments/createUploadSession"
    )
    item = json.loads(session.content)["AttachmentItem"]
    assert item == {
        "attachmentType": "file",
        "name": "Offert Åkeri AB.pdf",
        "size": total,
        "contentType": "application/pdf",
    }
    assert len(puts) == -(-total // UPLOAD_CHUNK_BYTES)
    received = b""
    for index, put in enumerate(puts):
        assert put.method == "PUT"
        assert str(put.url) == UPLOAD_URL
        # The upload URL carries its own token: never the mailbox's.
        assert "authorization" not in put.headers
        start = index * UPLOAD_CHUNK_BYTES
        assert len(put.content) <= 4 * 1024 * 1024
        assert put.headers["content-range"] == (
            f"bytes {start}-{start + len(put.content) - 1}/{total}"
        )
        received += put.content
    assert received == attachment.content
    _no_send(seen)


@pytest.mark.parametrize(
    "upload_url",
    [
        "http://outlook.office.com/upload",
        "https://evil.example.com/upload",
        "https://outlook.office.com.evil.example/upload",
        "https://outlook.office.com:8443/upload",
        None,
    ],
)
async def test_an_unexpected_upload_url_is_never_called(upload_url: str | None) -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"uploadUrl": upload_url})

    with pytest.raises(GraphError):
        await _provider(handle).add_attachments(CTX, DRAFT, [_pdf(INLINE_ATTACHMENT_LIMIT)])
    assert [r.method for r in seen] == ["POST"]


async def test_a_failed_chunk_raises() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, json={"uploadUrl": UPLOAD_URL})
        return httpx.Response(500, json={"error": {"code": "ErrorInternalServerError"}})

    with pytest.raises(GraphError) as raised:
        await _provider(handle).add_attachments(CTX, DRAFT, [_pdf(INLINE_ATTACHMENT_LIMIT)])
    assert raised.value.status == 500


async def test_deleting_a_half_made_draft_tolerates_it_being_gone() -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(404, json={"error": {"code": "ErrorItemNotFound"}})

    await _provider(handle).delete_draft(CTX, DRAFT)
    [request] = seen
    assert (request.method, request.url.raw_path.decode()) == (
        "DELETE",
        "/v1.0/me/messages/AAMk-utkast%2F1",
    )


def test_attaching_needs_no_scope_that_can_send() -> None:
    assert not any("send" in scope.lower() for scope in MICROSOFT_MAIL_SCOPES)
