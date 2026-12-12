"""Graph sync calls (#76) with a mocked transport: delta paging, the delta link, removed
entries, the `$filter` of an initial sync, bodies and headers only on request, and that a
stored cursor pointing anywhere but Graph is never followed. Plus the fake provider's
delta behaviour the engine relies on."""

from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from crm.core.config import get_settings
from crm.mail.fake_provider import FakeMailProvider
from crm.mail.graph.provider import MAX_BODY_CHARS, GraphMailProvider, UnexpectedCursor
from crm.mail.provider import ProviderContext

CTX = ProviderContext(mail_account_id="acc-1", access_token="fiktiv")  # noqa: S106
BASE = "https://graph.microsoft.com/v1.0/me/mailFolders/inbox/messages/delta"


def item(n: int) -> dict[str, Any]:
    return {
        "id": f"m{n}",
        "subject": f"Ämne {n}",
        "from": {"emailAddress": {"address": "bertil@exempel.example", "name": "Bertil"}},
        "toRecipients": [{"emailAddress": {"address": "anna@example.com"}}],
        "receivedDateTime": "2026-11-30T10:00:00Z",
        "isDraft": False,
    }


def provider(handler) -> GraphMailProvider:
    return GraphMailProvider(get_settings(), transport=httpx.MockTransport(handler))


async def test_initial_delta_filters_by_date_and_pages_to_a_delta_link() -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if "$skiptoken" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "value": [item(2), {"id": "m0", "@removed": {"reason": "deleted"}}],
                    "@odata.deltaLink": f"{BASE}?$deltatoken=d1",
                },
            )
        return httpx.Response(
            200, json={"value": [item(1)], "@odata.nextLink": f"{BASE}?$skiptoken=p2"}
        )

    graph = provider(handle)
    first = await graph.list_messages(CTX, "inbox", None, datetime(2026, 9, 1, tzinfo=UTC))
    query = parse_qs(urlsplit(str(seen[0].url)).query)
    assert query["$filter"] == ["receivedDateTime ge 2026-09-01T00:00:00Z"]
    assert "receivedDateTime" in query["$select"][0]
    assert 'IdType="ImmutableId"' in seen[0].headers["Prefer"]
    assert "odata.maxpagesize=50" in seen[0].headers["Prefer"]
    assert first.has_more and first.next_cursor == f"{BASE}?$skiptoken=p2"
    assert first.delta_cursor is None
    message = first.messages[0]
    assert (message.provider_message_id, message.folder_id) == ("m1", "inbox")
    assert message.from_ is not None and message.from_.address == "bertil@exempel.example"
    assert message.to[0].address == "anna@example.com"
    assert message.received_at == datetime(2026, 11, 30, 10, tzinfo=UTC)

    second = await graph.list_messages(CTX, "inbox", first.next_cursor, None)
    assert not second.has_more and second.next_cursor is None
    assert second.delta_cursor == f"{BASE}?$deltatoken=d1"
    assert [m.provider_message_id for m in second.messages] == ["m2"]
    assert second.removed_ids == ("m0",)


async def test_a_stored_cursor_must_point_at_graph() -> None:
    graph = provider(lambda request: httpx.Response(200, json={"value": []}))
    for cursor in ("https://evil.example/v1.0/me/x", "http://graph.microsoft.com/v1.0/me"):
        with pytest.raises(UnexpectedCursor):
            await graph.list_messages(CTX, "inbox", cursor, None)


async def test_history_lists_newest_first_without_a_delta_link() -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"value": [item(1)], "@odata.deltaLink": "ignored"})

    page = await provider(handle).list_history(CTX, "sentitems", None, None)
    assert seen[0].url.path.endswith("/me/mailFolders/sentitems/messages")
    assert parse_qs(urlsplit(str(seen[0].url)).query)["$orderby"] == ["receivedDateTime desc"]
    assert page.delta_cursor is None and page.messages[0].folder_id == "sentitems"


async def test_bodies_and_headers_only_when_asked_and_truncated() -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                **item(1),
                "body": {"contentType": "text", "content": "x" * (MAX_BODY_CHARS + 50)},
                "internetMessageHeaders": [
                    {"name": "Auto-Submitted", "value": "auto-replied"},
                    {"name": "X-Secret-Routing", "value": "intern"},
                ],
            },
        )

    graph = provider(handle)
    bare = await graph.get_message(CTX, "m1")
    full = await graph.get_message(CTX, "m1", include_body=True, include_headers=True)
    assert bare.body_text is None and bare.headers is None
    assert "body" not in parse_qs(urlsplit(str(seen[0].url)).query)["$select"][0].split(",")
    assert 'outlook.body-content-type="text"' in seen[1].headers["Prefer"]
    assert full.body_text is not None and len(full.body_text) == MAX_BODY_CHARS
    assert full.headers == {"Auto-Submitted": "auto-replied"}


async def test_the_fake_gives_a_delta_cursor_and_then_only_new_messages() -> None:
    fake = FakeMailProvider()
    cursor = None
    while True:
        page = await fake.list_messages(CTX, "inbox", cursor, None)
        if not page.has_more:
            break
        cursor = page.next_cursor
    assert page.delta_cursor
    nothing = await fake.list_messages(CTX, "inbox", page.delta_cursor, None)
    assert nothing.messages == ()
    newest = page.messages[-1] if page.messages else None
    assert newest is not None
    from dataclasses import replace

    fake.add_message(replace(newest, provider_message_id="ny-1"))
    changes = await fake.list_messages(CTX, "inbox", nothing.delta_cursor, None)
    assert [m.provider_message_id for m in changes.messages] == ["ny-1"]


async def test_search_uses_kql_participants_without_filter_or_orderby() -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        if "/me/mailFolders/" in request.url.path:
            alias = request.url.path.rsplit("/", 1)[1]
            if alias == "junkemail":
                return httpx.Response(404, json={"error": {"code": "ErrorItemNotFound"}})
            return httpx.Response(200, json={"id": f"AAMk-{alias}"})
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "value": [
                    {**item(1), "parentFolderId": "AAMk-sentitems"},
                    {**item(2), "parentFolderId": "AAMk-inbox"},
                    {**item(3), "parentFolderId": "AAMk-kunder"},
                ],
                "@odata.nextLink": f"{BASE}?p=2",
            },
        )

    page = await provider(handle).search_messages(CTX, "bertil@exempel.example", None)
    query = parse_qs(urlsplit(str(seen[0].url)).query)
    assert seen[0].url.path.endswith("/me/messages")
    assert query["$search"] == ['"participants:bertil@exempel.example"']
    assert "$filter" not in query and "$orderby" not in query
    # Named like the delta sync names them, so the ingestor can tell the inbox apart.
    assert [m.folder_id for m in page.messages] == ["sentitems", "inbox", "AAMk-kunder"]
    assert page.has_more and page.delta_cursor is None


async def test_the_fake_searches_every_folder_for_a_participant() -> None:
    fake = FakeMailProvider()
    everything = []
    cursor = None
    for folder in ("inbox", "sentitems"):
        page = await fake.list_messages(CTX, folder, None, None)
        everything += list(page.messages)
    sample = everything[0]
    address = (sample.from_ or sample.to[0]).address
    found = await fake.search_messages(CTX, address.upper(), cursor)
    assert found.messages and all(
        address.lower() in [p.address.lower() for p in (m.from_, *m.to, *m.cc, *m.bcc) if p]
        for m in found.messages
    )


async def test_folders_resolve_well_known_ones_and_walk_children() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        aliases = {"inbox": "AAMk-in", "sentitems": "AAMk-sent", "deleteditems": "AAMk-del"}
        for alias, folder_id in aliases.items():
            if path.endswith(f"/mailFolders/{alias}"):
                return httpx.Response(200, json={"id": folder_id})
        if path.endswith("/mailFolders/junkemail"):
            return httpx.Response(404, json={"error": {"code": "ErrorItemNotFound"}})
        if path.endswith("/AAMk-in/childFolders"):
            return httpx.Response(
                200,
                json={
                    "value": [{"id": "AAMk-kunder", "displayName": "Kunder", "childFolderCount": 0}]
                },
            )
        if path.endswith("/me/mailFolders"):
            return httpx.Response(
                200,
                json={
                    "value": [
                        {"id": "AAMk-in", "displayName": "Inkorgen", "childFolderCount": 1},
                        {"id": "AAMk-sent", "displayName": "Skickat", "childFolderCount": 0},
                        {"id": "AAMk-del", "displayName": "Borttaget", "childFolderCount": 0},
                    ]
                },
            )
        return httpx.Response(404, json={"error": {"code": "ErrorItemNotFound"}})

    folders = await provider(handle).list_folders(CTX)
    by_id = {f.id: f for f in folders}
    assert by_id["AAMk-in"].well_known == "inbox" and by_id["AAMk-del"].well_known == "deleteditems"
    assert by_id["AAMk-kunder"].parent_id == "AAMk-in" and by_id["AAMk-kunder"].well_known is None
    assert [f.id for f in folders].index("AAMk-in") < [f.id for f in folders].index("AAMk-kunder")
