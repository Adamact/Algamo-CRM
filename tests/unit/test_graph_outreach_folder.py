"""The "CRM-utskick" folder (#144) against a mocked Graph: found by name, created once
(a race's 409 looks again), drafts created and looked up in it, and never a send call
(R1)."""

import json
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from crm.core.config import get_settings
from crm.mail.graph.client import GraphError
from crm.mail.graph.provider import GraphMailProvider
from crm.mail.provider import Address, DraftInput, ProviderContext

CTX = ProviderContext(mail_account_id="acc-1", access_token="fiktiv-access")  # noqa: S106
FOLDER = "AAMkFolder/utskick="


def _provider(handle: Any) -> GraphMailProvider:
    async def no_sleep(_seconds: float) -> None:
        return None

    return GraphMailProvider(get_settings(), transport=httpx.MockTransport(handle), sleep=no_sleep)


def _no_send(requests: list[httpx.Request]) -> None:
    for request in requests:
        segments = {s.lower() for s in request.url.path.split("/")}
        assert not segments & {"send", "sendmail", "reply", "replyall", "forward"}


def _query(request: httpx.Request) -> dict[str, list[str]]:
    return parse_qs(request.url.query.decode())


async def test_an_existing_folder_is_found_by_its_name() -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "value": [
                    {"id": "other", "displayName": "CRM-utskick-gammal"},
                    {"id": FOLDER, "displayName": "CRM-utskick"},
                ]
            },
        )

    assert await _provider(handle).ensure_folder(CTX, "CRM-utskick") == FOLDER
    [request] = seen
    assert (request.method, request.url.path) == ("GET", "/v1.0/me/mailFolders")
    assert _query(request)["$filter"] == ["displayName eq 'CRM-utskick'"]


async def test_a_missing_folder_is_created_and_a_race_looks_again() -> None:
    seen: list[httpx.Request] = []
    lookups = iter([{"value": []}, {"value": [{"id": FOLDER, "displayName": "CRM-utskick"}]}])

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.method == "GET":
            return httpx.Response(200, json=next(lookups))
        return httpx.Response(409, json={"error": {"code": "ErrorFolderExists"}})

    assert await _provider(handle).ensure_folder(CTX, "CRM-utskick") == FOLDER
    assert [r.method for r in seen] == ["GET", "POST", "GET"]
    assert json.loads(seen[1].content) == {"displayName": "CRM-utskick"}
    _no_send(seen)

    def refuse(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"value": []})
        return httpx.Response(403, json={"error": {"code": "ErrorAccessDenied"}})

    with pytest.raises(GraphError) as raised:
        await _provider(refuse).ensure_folder(CTX, "CRM-utskick")
    assert raised.value.status == 403


async def test_a_draft_is_created_and_found_in_the_folder_never_sent() -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.method == "POST":
            return httpx.Response(201, json={"id": "AAMk-utkast", "webLink": "https://x"})
        return httpx.Response(200, json={"value": [{"id": "AAMk-utkast", "webLink": "https://x"}]})

    provider = _provider(handle)
    draft = DraftInput(
        to=(Address("kund@example.com", "Kund Öberg"),),
        subject="Samarbete",
        body_html="<p>Hej</p>",
        body_text="Hej",
        correlation_id="1b2f0a3e-0000-4000-8000-000000000001",
        folder_id=FOLDER,
    )
    created = await provider.create_draft(CTX, draft)
    found = await provider.find_draft(CTX, draft.correlation_id, FOLDER)
    assert created.provider_message_id == "AAMk-utkast"
    assert found is not None and found.provider_message_id == "AAMk-utkast"

    create, lookup = seen
    folder_path = "/v1.0/me/mailFolders/AAMkFolder%2Futskick%3D/messages"
    assert (create.method, create.url.raw_path.decode()) == ("POST", folder_path)
    body = json.loads(create.content)
    assert [r["emailAddress"]["address"] for r in body["toRecipients"]] == ["kund@example.com"]
    assert body["ccRecipients"] == []
    assert "bccRecipients" not in body
    assert lookup.url.raw_path.decode().startswith(folder_path)
    _no_send(seen)


async def test_without_a_folder_drafts_stay_in_drafts() -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"value": []})

    assert await _provider(handle).find_draft(CTX, "x") is None
    assert seen[0].url.path == "/v1.0/me/mailFolders/drafts/messages"
