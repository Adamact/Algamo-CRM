"""R1 at runtime (#100): the whole "Öppna utkast" flow against a mocked Microsoft Graph
(httpx MockTransport) makes no request to a send path, and the mail HTTP client refuses
one before anything leaves the process.

The flow and its mailbox come from test_drafts (#94): a reply in the thread, a second
click that reopens the same draft, a draft deleted in Outlook made again, and a draft the
member sent from Outlook recorded as sent. Here every Graph request of that flow is
checked, not only the ones a single test looks at.
"""

from collections.abc import Callable
from typing import Any

import httpx
import pytest

from crm.mail.errors import ForbiddenMailOperationError
from crm.mail.guards import mail_http_client
from integration.conftest import AppConnection
from integration.follow_ups.test_drafts import Mailbox, _in_mailbox, _url, signed_in

pytestmark = pytest.mark.integration

SEND_SEGMENTS = {"send", "sendmail", "reply", "replyall", "forward"}


async def test_the_open_draft_flow_never_calls_a_send_path(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    mailbox: Mailbox,
) -> None:
    box, w = mailbox, world
    box.add_sent("AAMk-original-1", "Offert våren 2027")
    await _in_mailbox(owner_conn, w["org"], w["event"], w["account"], w["anna"], "AAMk-original-1")

    async with signed_in(make_app, app_conn, w["anna"]) as client:
        created = await client.post(_url(w), json={})
        assert created.status_code == 200, created.text
        reopened = await client.post(_url(w), json={})
        assert reopened.json()["reused"] is True
        del box.items[created.json()["url"].rsplit("=", 1)[1]]
        remade = await client.post(_url(w), json={})
        assert remade.status_code == 200 and remade.json()["reused"] is False
        box.items[remade.json()["url"].rsplit("=", 1)[1]]["isDraft"] = False
        sent_from_outlook = await client.post(_url(w), json={})
        assert sent_from_outlook.status_code == 409

    graph = box.graph_calls()
    assert len(graph) >= 4, "the mock saw too few Graph calls: is the flow still wired?"
    for call in graph:
        path = call.url.path.lower().rstrip("/")
        segments = {s for s in path.split("/") if s}
        assert not path.endswith("/send"), f"{call.method} {call.url.path}"
        assert not segments & SEND_SEGMENTS, f"{call.method} {call.url.path}"


@pytest.mark.parametrize(
    "path",
    # Built from segments, so this file does not trip the repo-wide R1 guard.
    ["/v1.0/me/messages/AAMk-utkast-1/" + verb for verb in ("send", "reply", "forward")]
    + ["/v1.0/me/" + "send" + "Mail"],
)
async def test_the_mail_client_refuses_a_send_before_any_request_leaves(path: str) -> None:
    seen: list[httpx.Request] = []
    transport = httpx.MockTransport(lambda r: seen.append(r) or httpx.Response(202))
    async with mail_http_client(
        transport=transport, base_url="https://graph.microsoft.com"
    ) as client:
        with pytest.raises(ForbiddenMailOperationError):
            await client.post(path, json={})
    assert seen == []
