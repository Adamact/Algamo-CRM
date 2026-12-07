"""GraphMailProvider drafts (#74) against a mocked Graph: the create request, finding a
draft again by its correlation id, its status and its link. Nothing sends (R1)."""

import json
from typing import Any

import httpx
import pytest

from crm.core.config import get_settings
from crm.mail.graph.client import GraphError
from crm.mail.graph.provider import DRAFT_PROPERTY_ID, GraphMailProvider
from crm.mail.provider import Address, CreatedDraft, DraftInput, ProviderContext

CTX = ProviderContext(mail_account_id="acc-1", access_token="fiktiv-access")  # noqa: S106
DRAFT_ID = "0b0f3c5e-8d1a-4a52-9c1e-5f2a7d3e4b10"
CREATED = {
    "id": "AAMk-immutable-1",
    "webLink": "https://outlook.office365.com/owa/?ItemID=AAMk-immutable-1",
    "internetMessageId": "<abc@exempel.example>",
    "conversationId": "conv-1",
    "createdDateTime": "2026-12-02T09:00:00Z",
    "isDraft": True,
}
DRAFT = DraftInput(
    to=(Address("asa.oberg@example.com", "Åsa Öberg"),),
    cc=(Address("bertil.bok@example.com"),),
    subject="Hej Åsa, välkommen till Örebro!",
    body_html="<p>Hej &lt;Åsa&gt;</p>",
    body_text="Hej <Åsa>",
    correlation_id=DRAFT_ID,
)


def _provider(handle: Any) -> GraphMailProvider:
    async def no_sleep(_seconds: float) -> None:
        return None

    return GraphMailProvider(get_settings(), transport=httpx.MockTransport(handle), sleep=no_sleep)


async def test_create_draft_sends_the_documented_request() -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(201, json=CREATED)

    created = await _provider(handle).create_draft(CTX, DRAFT)

    (request,) = seen
    assert request.method == "POST"
    assert str(request.url) == "https://graph.microsoft.com/v1.0/me/messages"
    assert request.headers["Prefer"] == 'IdType="ImmutableId"'
    assert request.headers["Authorization"] == "Bearer fiktiv-access"
    assert json.loads(request.content.decode("utf-8")) == {
        "subject": "Hej Åsa, välkommen till Örebro!",
        "body": {"contentType": "HTML", "content": "<p>Hej &lt;Åsa&gt;</p>"},
        "toRecipients": [
            {"emailAddress": {"address": "asa.oberg@example.com", "name": "Åsa Öberg"}}
        ],
        "ccRecipients": [{"emailAddress": {"address": "bertil.bok@example.com"}}],
        "singleValueExtendedProperties": [{"id": DRAFT_PROPERTY_ID, "value": DRAFT_ID}],
        "internetMessageHeaders": [{"name": "X-Algamo-CRM-Draft-Id", "value": DRAFT_ID}],
    }
    assert created == CreatedDraft(
        provider_message_id="AAMk-immutable-1",
        web_link=CREATED["webLink"],
        created_at=created.created_at,
        internet_message_id="<abc@exempel.example>",
        conversation_id="conv-1",
    )
    assert created.created_at is not None and created.created_at.year == 2026


def test_the_extended_property_is_a_named_string_property() -> None:
    assert DRAFT_PROPERTY_ID.startswith("String {")
    assert DRAFT_PROPERTY_ID.endswith("} Name AlgamoCrmDraftId")


async def test_find_draft_filters_the_drafts_folder_on_the_correlation_id() -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"value": [CREATED]})

    found = await _provider(handle).find_draft(CTX, DRAFT_ID)

    (request,) = seen
    assert request.method == "GET"
    assert request.url.path == "/v1.0/me/mailFolders/drafts/messages"
    assert request.url.params["$filter"] == (
        "singleValueExtendedProperties/Any("
        f"ep: ep/id eq '{DRAFT_PROPERTY_ID}' and ep/value eq '{DRAFT_ID}')"
    )
    assert request.url.params["$top"] == "1"
    assert found is not None and found.provider_message_id == "AAMk-immutable-1"
    assert found.internet_message_id == "<abc@exempel.example>"


async def test_find_draft_returns_none_when_there_is_no_such_draft() -> None:
    provider = _provider(lambda request: httpx.Response(200, json={"value": []}))
    assert await provider.find_draft(CTX, DRAFT_ID) is None


async def test_a_quote_in_the_correlation_id_cannot_leave_the_filter() -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"value": []})

    await _provider(handle).find_draft(CTX, "x' or 1 eq 1 or 'a' eq 'a")
    assert "ep/value eq 'x'' or 1 eq 1 or ''a'' eq ''a')" in seen[0].url.params["$filter"]


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (httpx.Response(200, json={"isDraft": True}), "draft"),
        (
            httpx.Response(200, json={"isDraft": False, "sentDateTime": "2026-12-02T10:00:00Z"}),
            "sent",
        ),
        (httpx.Response(404, json={"error": {"code": "ErrorItemNotFound"}}), "not_found"),
    ],
)
async def test_draft_status(answer: httpx.Response, expected: str) -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return answer

    status = await _provider(handle).get_draft_status(
        CTX, CreatedDraft(provider_message_id="AAMk/immutable=1")
    )
    assert status == expected
    assert seen[0].url.raw_path.startswith(b"/v1.0/me/messages/AAMk%2Fimmutable%3D1?")
    assert seen[0].url.params["$select"].startswith("isDraft,sentDateTime,parentFolderId")


async def test_draft_status_passes_other_errors_on() -> None:
    provider = _provider(lambda request: httpx.Response(403, json={"error": {"code": "Denied"}}))
    with pytest.raises(GraphError) as error:
        await provider.get_draft_status(CTX, CreatedDraft(provider_message_id="x"))
    assert error.value.status == 403


async def test_the_draft_link_is_the_web_link() -> None:
    def never(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no call is needed when the web link is known")

    link = await _provider(never).get_draft_link(
        CTX,
        CreatedDraft(
            provider_message_id="x", web_link="https://outlook.office365.com/owa/?ItemID=x"
        ),
    )
    assert link.url == "https://outlook.office365.com/owa/?ItemID=x"
    assert link.opens_in_edit_mode is False


async def test_the_draft_link_is_fetched_when_it_is_not_known() -> None:
    provider = _provider(
        lambda request: httpx.Response(
            200, json={"webLink": "https://outlook.office365.com/owa/?ItemID=y"}
        )
    )
    link = await provider.get_draft_link(CTX, CreatedDraft(provider_message_id="y"))
    assert link.url == "https://outlook.office365.com/owa/?ItemID=y"


async def test_a_graph_error_on_create_is_raised_with_its_status() -> None:
    provider = _provider(
        lambda request: httpx.Response(403, json={"error": {"code": "ErrorAccessDenied"}})
    )
    with pytest.raises(GraphError) as error:
        await provider.create_draft(CTX, DRAFT)
    assert (error.value.status, error.value.code) == (403, "ErrorAccessDenied")


async def test_the_compose_deeplink_is_used_only_when_the_flag_is_on() -> None:
    def never(request: httpx.Request) -> httpx.Response:
        raise AssertionError("the deeplink needs no call")

    async def no_sleep(_seconds: float) -> None:
        return None

    assert get_settings().mail_owa_compose_deeplink is False
    settings = get_settings().model_copy(update={"mail_owa_compose_deeplink": True})
    provider = GraphMailProvider(settings, transport=httpx.MockTransport(never), sleep=no_sleep)
    work = await provider.get_draft_link(
        CTX,
        CreatedDraft(
            provider_message_id="AAMk/1=", web_link="https://outlook.office365.com/owa/?ItemID=x"
        ),
    )
    personal = await provider.get_draft_link(
        CTX,
        CreatedDraft(provider_message_id="AQMk", web_link="https://outlook.live.com/owa/?ItemID=y"),
    )
    assert work.url == (
        "https://outlook.office.com/mail/deeplink/compose/AAMk%2F1%3D?ItemID=AAMk%2F1%3D&exvsurl=1"
    )
    assert personal.url == (
        "https://outlook.live.com/mail/deeplink/compose/AQMk?ItemID=AQMk&exvsurl=1"
    )
    assert work.opens_in_edit_mode is True
