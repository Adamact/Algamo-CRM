"""The Gmail metadata client (#125) with a mocked transport: GET-only reads of exactly the
calls the sync needs, error codes instead of Google's text, the metadata of a message
turned into the provider-neutral message without a body, and the connect URL with one
scope. Fictional data only (R2); nothing talks to Google."""

from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from crm.core.config import Settings
from crm.mail.errors import ForbiddenMailOperationError
from crm.mail.google import client as gmail_client
from crm.mail.google import oauth
from crm.mail.google.client import GmailClient, GmailError, assert_allowed_gmail_request
from crm.mail.google.messages import folder_of, to_provider_message
from crm.mail.google.scopes import GMAIL_METADATA_SCOPE
from crm.mail.google.sync import backoff
from crm.mail.graph.provider import MailConnectError

ME = "saga.lind@example.com"


def _settings(**values: Any) -> Settings:
    base = {
        "database_url": "postgresql://crm_app:x@127.0.0.1:5437/crm_test",
        "session_secret": "s" * 48,
        "google_client_id": "fiktiv-klient.apps.googleusercontent.com",
        "google_client_secret": "fiktiv-hemlighet",
        "gmail_sync_enabled": True,
        "app_base_url": "https://crm.example.com",
    }
    return Settings(**{**base, **values})


def _client(handler: Any) -> tuple[GmailClient, httpx.AsyncClient]:
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return GmailClient(http, "ya29.fiktiv"), http


def _raw(**values: Any) -> dict[str, Any]:
    headers = {
        "From": "Åsa Öberg <asa.oberg@example.com>",
        "To": f"Saga Lind <{ME}>",
        "Subject": "SV:  Sponsring   2027",
        "Date": "Mon, 07 Dec 2026 09:15:00 +0100",
        "Message-ID": "<svar-1@mail.example.com>",
        "In-Reply-To": "<utskick-1@mail.example.com>",
        "References": "<rot-1@mail.example.com> <utskick-1@mail.example.com>",
        **values.pop("headers", {}),
    }
    return {
        "id": "18c0ffee",
        "threadId": "18c0ffee",
        "labelIds": ["INBOX", "UNREAD"],
        "snippet": "Tack för mejlet, vi återkommer",
        "internalDate": str(int(datetime(2026, 12, 7, 8, 16, tzinfo=UTC).timestamp() * 1000)),
        "payload": {"headers": [{"name": k, "value": v} for k, v in headers.items()]},
        **values,
    }


# --- the R1 guard ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "url"),
    [
        ("POST", "https://gmail.googleapis.com/gmail/v1/users/me/messages"),
        ("POST", "https://gmail.googleapis.com/gmail/v1/users/me/drafts"),
        ("GET", "https://gmail.googleapis.com/gmail/v1/users/me/drafts"),
        ("GET", "https://gmail.googleapis.com/gmail/v1/users/me/settings/forwardingAddresses"),
        ("DELETE", "https://gmail.googleapis.com/gmail/v1/users/me/messages/abc"),
        ("GET", "https://gmail.googleapis.com/gmail/v1/users/me/messages/abc/attachments/x"),
        ("GET", "http://gmail.googleapis.com/gmail/v1/users/me/profile"),
        ("GET", "https://example.com/gmail/v1/users/me/profile"),
        ("GET", "https://gmail.googleapis.com/gmail/v1/users/anna@example.com/profile"),
    ],
)
def test_only_the_metadata_reads_are_allowed(method: str, url: str) -> None:
    with pytest.raises(ForbiddenMailOperationError):
        assert_allowed_gmail_request(method, url)


@pytest.mark.parametrize("path", ["profile", "messages", "messages/18c0ffee", "history"])
def test_the_metadata_reads_pass(path: str) -> None:
    assert_allowed_gmail_request("GET", f"https://gmail.googleapis.com/gmail/v1/users/me/{path}")


def test_nothing_in_the_gmail_modules_can_send() -> None:
    from crm.mail.google import messages, service, sync

    for module in (gmail_client, oauth, messages, service, sync):
        for name in dir(module):
            assert "send" not in name.lower(), (module.__name__, name)
    for cls in (GmailClient,):
        assert [n for n in dir(cls) if "send" in n.lower()] == []


async def test_the_http_client_refuses_a_send_before_it_leaves_the_process() -> None:
    seen: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, json={})

    gmail_client.use_transport(httpx.MockTransport(handle))
    try:
        async with gmail_client.http_client() as http:
            with pytest.raises(ForbiddenMailOperationError):
                await http.post("https://gmail.googleapis.com/gmail/v1/users/me/messages/send")
    finally:
        gmail_client.use_transport(None)
    assert seen == []


# --- the client ---------------------------------------------------------------------------


async def test_reads_are_gets_with_the_metadata_format_and_header_list() -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_raw())

    client, http = _client(handle)
    async with http:
        await client.get_metadata("18c0ffee")
    (request,) = seen
    query = parse_qs(urlsplit(str(request.url)).query)
    assert request.method == "GET"
    assert request.headers["authorization"] == "Bearer ya29.fiktiv"
    assert query["format"] == ["metadata"]
    assert set(query["metadataHeaders"]) >= {"From", "To", "Subject", "Message-ID", "References"}


@pytest.mark.parametrize(
    ("status", "body", "headers", "kind", "code", "retry"),
    [
        (401, {}, {}, "message", "unauthorized", None),
        (404, {}, {}, "message", "not_found", None),
        (404, {}, {}, "history", "history_expired", None),
        (429, {}, {"Retry-After": "30"}, "message", "rate_limited", 30.0),
        (
            403,
            {"error": {"errors": [{"reason": "userRateLimitExceeded"}]}},
            {},
            "message",
            "rate_limited",
            None,
        ),
        (
            403,
            {"error": {"errors": [{"reason": "insufficientPermissions"}]}},
            {},
            "message",
            "forbidden",
            None,
        ),
        (503, {}, {}, "message", "unavailable", None),
    ],
)
async def test_errors_are_codes(
    status: int, body: Any, headers: dict[str, str], kind: str, code: str, retry: float | None
) -> None:
    client, http = _client(lambda _r: httpx.Response(status, json=body, headers=headers))
    async with http:
        with pytest.raises(GmailError) as caught:
            if kind == "history":
                await client.history("1000", None)
            else:
                await client.get_metadata("18c0ffee")
    assert (caught.value.code, caught.value.retry_after) == (code, retry)


async def test_a_network_failure_is_unavailable() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("nere", request=request)

    client, http = _client(handle)
    async with http:
        with pytest.raises(GmailError) as caught:
            await client.profile()
    assert caught.value.code == "unavailable"


async def test_history_keeps_sent_and_inbox_messages_and_where_to_resume() -> None:
    def message(gmail_id: str, *labels: str) -> dict[str, Any]:
        return {"id": gmail_id, "threadId": gmail_id, "labelIds": list(labels)}

    body = {
        "history": [
            {"id": "1001", "messagesAdded": [{"message": message("a", "SENT")}]},
            {"id": "1002", "messagesAdded": [{"message": message("b", "DRAFT")}]},
            {"id": "1003", "messagesAdded": [{"message": message("c", "INBOX", "SPAM")}]},
            {"id": "1004", "messagesAdded": [{"message": message("d", "INBOX")}]},
            {
                "id": "1005",
                "labelsAdded": [{"message": message("e", "INBOX"), "labelIds": ["INBOX"]}],
            },
            {
                "id": "1006",
                "labelsAdded": [{"message": message("f", "INBOX"), "labelIds": ["STARRED"]}],
            },
            {"id": "1007", "messagesAdded": [{"message": message("a", "SENT")}]},
        ],
        "historyId": "1010",
        "nextPageToken": "nästa",
    }
    client, http = _client(lambda _r: httpx.Response(200, json=body))
    async with http:
        page = await client.history("1000", None)
    assert page.message_ids == ("a", "d", "e")
    assert (page.history_id, page.next_page_token, page.last_record_id) == ("1010", "nästa", "1007")


# --- the message ----------------------------------------------------------------------------


def test_metadata_becomes_a_message_without_a_body() -> None:
    message = to_provider_message(_raw())
    assert message is not None
    assert message.provider_message_id == "gmail:18c0ffee"
    assert message.internet_message_id == "<svar-1@mail.example.com>"
    # The thread's RFC root, the same in every member's mailbox.
    assert message.conversation_id == "<rot-1@mail.example.com>"
    assert message.folder_id == "inbox"
    assert message.subject == "SV: Sponsring 2027"
    assert message.from_ is not None and message.from_.address == "asa.oberg@example.com"
    assert message.from_.name == "Åsa Öberg"
    assert [a.address for a in message.to] == [ME]
    # Never a body: not even Google's snippet.
    assert (message.body_text, message.body_preview) == (None, "")
    assert "Tack för mejlet" not in repr(message)
    assert message.sent_at == datetime(2026, 12, 7, 8, 15, tzinfo=UTC)
    assert message.received_at == datetime(2026, 12, 7, 8, 16, tzinfo=UTC)


def test_a_sent_message_is_dated_by_gmail_and_auto_reply_headers_are_kept() -> None:
    message = to_provider_message(
        _raw(labelIds=["SENT", "INBOX"], headers={"Auto-Submitted": "auto-replied"})
    )
    assert message is not None
    assert message.folder_id == "sentitems"
    assert message.sent_at == datetime(2026, 12, 7, 8, 16, tzinfo=UTC)
    assert message.headers is not None and message.headers["Auto-Submitted"] == "auto-replied"


@pytest.mark.parametrize(
    ("labels", "folder"),
    [
        (["SENT"], "sentitems"),
        (["INBOX", "CATEGORY_UPDATES"], "inbox"),
        (["DRAFT"], None),
        (["INBOX", "SPAM"], None),
        (["TRASH", "SENT"], None),
        (["IMPORTANT"], None),
        ([], None),
    ],
)
def test_which_messages_are_synced(labels: list[str], folder: str | None) -> None:
    assert folder_of(labels) == folder


def test_a_malformed_header_is_left_out_and_never_fatal() -> None:
    raw = _raw(headers={"From": "inte en adress", "Date": "igår"})
    raw["payload"]["headers"].append({"name": "Bad:Name", "value": "x"})
    raw["payload"]["headers"].append({"name": "X-Line", "value": "a\r\nInjected: yes"})
    message = to_provider_message(raw)
    assert message is not None
    assert message.from_ is None
    assert message.sent_at == message.received_at
    assert "Injected" not in (message.headers or {})


# --- connecting ---------------------------------------------------------------------------


def test_the_authorization_url_has_one_scope_offline_and_pkce() -> None:
    url = oauth.authorization_url(
        _settings(), state="tillstånd", code_challenge="c" * 43, login_hint=ME
    )
    query = parse_qs(urlsplit(url).query)
    assert query["scope"] == [GMAIL_METADATA_SCOPE]
    assert query["access_type"] == ["offline"]
    assert query["prompt"] == ["consent"]
    assert query["include_granted_scopes"] == ["false"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["redirect_uri"] == ["https://crm.example.com/api/mail/google/callback"]
    assert query["login_hint"] == [ME]


def test_gmail_is_offered_only_when_switched_on_and_configured() -> None:
    assert oauth.is_enabled(_settings())
    assert not oauth.is_enabled(_settings(gmail_sync_enabled=False))
    assert not oauth.is_enabled(_settings(google_client_secret=None))


def _token_server(answer: httpx.Response, revoked: list[str]) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/revoke":
            revoked.append(parse_qs(request.content.decode())["token"][0])
            return httpx.Response(200)
        return answer

    return httpx.MockTransport(handle)


async def test_a_refresh_keeps_the_refresh_token_and_maps_invalid_grant() -> None:
    revoked: list[str] = []
    ok = httpx.Response(
        200, json={"access_token": "ya29.ny", "expires_in": 3599, "scope": GMAIL_METADATA_SCOPE}
    )
    gmail_client.use_transport(_token_server(ok, revoked))
    try:
        tokens = await oauth.refresh(_settings(), "1//fiktiv-refresh")
        assert (tokens.access_token, tokens.refresh_token) == ("ya29.ny", "1//fiktiv-refresh")
        assert "ya29" not in repr(tokens)
        gmail_client.use_transport(
            _token_server(httpx.Response(400, json={"error": "invalid_grant"}), revoked)
        )
        with pytest.raises(MailConnectError) as caught:
            await oauth.refresh(_settings(), "1//fiktiv-refresh")
        assert caught.value.code == "invalid_grant"
        gmail_client.use_transport(_token_server(httpx.Response(502), revoked))
        with pytest.raises(MailConnectError) as caught:
            await oauth.refresh(_settings(), "1//fiktiv-refresh")
        assert caught.value.code == "transient"
    finally:
        gmail_client.use_transport(None)
    assert revoked == []


async def test_a_refresh_that_gains_a_forbidden_scope_is_revoked() -> None:
    revoked: list[str] = []
    answer = httpx.Response(
        200,
        json={
            "access_token": "ya29.ny",
            "expires_in": 3599,
            "scope": f"{GMAIL_METADATA_SCOPE} https://www.googleapis.com/auth/gmail.readonly",
        },
    )
    gmail_client.use_transport(_token_server(answer, revoked))
    try:
        with pytest.raises(MailConnectError) as caught:
            await oauth.refresh(_settings(), "1//fiktiv-refresh")
    finally:
        gmail_client.use_transport(None)
    # tokens.py turns this code into needs_reauth / forbidden_scope.
    assert caught.value.code == "send_scope"
    assert revoked == ["1//fiktiv-refresh"]


def test_backoff_grows_honours_retry_after_and_stops_at_six_hours() -> None:
    assert backoff(1).total_seconds() == 300
    assert backoff(2).total_seconds() == 600
    assert backoff(1, retry_after=900).total_seconds() == 900
    assert backoff(30).total_seconds() == 6 * 3600
