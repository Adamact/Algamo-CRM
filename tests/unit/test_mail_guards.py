"""The mail module's R1 guards (#68): the scope list, the scope parameter, granted-scope
checks and the HTTP client that refuses send calls before any network I/O."""

import httpx
import pytest

from crm.mail.errors import ForbiddenMailOperationError, ForbiddenMailScopeError
from crm.mail.guards import assert_allowed_mail_request, assert_no_send_scope, mail_http_client
from crm.mail.scopes import MICROSOFT_MAIL_SCOPES, build_scope_param
from crm.security.forbidden_scopes import FORBIDDEN_MAIL_SCOPES

GRAPH = "https://graph.microsoft.com/v1.0"


def test_the_scope_list_is_exactly_these_five() -> None:
    # Adding or removing a scope must fail here: every change needs a deliberate review.
    assert set(MICROSOFT_MAIL_SCOPES) == {
        "openid",
        "email",
        "offline_access",
        "https://graph.microsoft.com/User.Read",
        "https://graph.microsoft.com/Mail.ReadWrite",
    }
    assert len(MICROSOFT_MAIL_SCOPES) == 5


def test_the_scope_param_joins_the_allowed_scopes() -> None:
    assert build_scope_param() == " ".join(MICROSOFT_MAIL_SCOPES)


@pytest.mark.parametrize(
    "scope",
    [
        *FORBIDDEN_MAIL_SCOPES,
        "https://graph.microsoft.com/Mail.Send",
        "https://example.com/.default",
        "Something.SEND.Else",
    ],
)
def test_the_scope_param_refuses_send_and_catch_all_scopes(scope: str) -> None:
    with pytest.raises(ForbiddenMailScopeError):
        build_scope_param([*MICROSOFT_MAIL_SCOPES, scope])


@pytest.mark.parametrize(
    "granted",
    [
        "openid Mail.ReadWrite Mail.Send",
        ["https://graph.microsoft.com/Mail.Send.Shared"],
        "https://mail.google.com/",
        ["https://www.googleapis.com/auth/gmail.compose"],
        ["https://www.googleapis.com/auth/gmail.modify"],
        ["https://www.googleapis.com/auth/gmail.send"],
    ],
)
def test_granted_send_scopes_are_refused(granted: str | list[str]) -> None:
    with pytest.raises(ForbiddenMailScopeError):
        assert_no_send_scope(granted)


@pytest.mark.parametrize(
    "granted",
    [
        " ".join(MICROSOFT_MAIL_SCOPES),
        ["Mail.ReadWrite", "User.Read", "offline_access"],
        ["https://www.googleapis.com/auth/gmail.metadata"],
    ],
)
def test_read_and_draft_scopes_are_fine(granted: str | list[str]) -> None:
    assert_no_send_scope(granted)


@pytest.mark.parametrize(
    "url",
    [
        f"{GRAPH}/me/sendMail",
        f"{GRAPH}/users/abc/sendmail",
        f"{GRAPH}/me/messages/AAMkAD/send",
        "https://gmail.googleapis.com/gmail/v1/users/me/drafts/send",
        "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
        "/me/messages/abc/SEND?x=1",
        f"{GRAPH}/me/messages/AAMkAD/reply",
        f"{GRAPH}/me/messages/AAMkAD/replyAll",
        f"{GRAPH}/users/abc/messages/AAMkAD/forward",
        "/me/messages/abc/Forward?x=1",
    ],
)
def test_send_requests_are_refused(url: str) -> None:
    with pytest.raises(ForbiddenMailOperationError):
        assert_allowed_mail_request("POST", url)


@pytest.mark.parametrize(
    "url",
    [
        f"{GRAPH}/me/messages",
        f"{GRAPH}/me/messages?$select=sentDateTime",
        f"{GRAPH}/me/mailFolders/sentitems/messages",
        f"{GRAPH}/me/messages/AAMkAD",
        f"{GRAPH}/me/messages/AAMkAD/createReply",
        f"{GRAPH}/me/messages/AAMkAD/createReplyAll",
        f"{GRAPH}/me/messages/AAMkAD/createForward",
        "https://gmail.googleapis.com/gmail/v1/users/me/messages?q=is:sent",
    ],
)
def test_reading_and_drafting_is_allowed(url: str) -> None:
    assert_allowed_mail_request("GET", url)
    assert_allowed_mail_request("POST", url)


async def test_the_client_refuses_send_calls_before_any_network_io() -> None:
    reached: list[str] = []

    def transport(request: httpx.Request) -> httpx.Response:
        reached.append(str(request.url))
        return httpx.Response(202)

    async with mail_http_client(transport=httpx.MockTransport(transport)) as client:
        with pytest.raises(ForbiddenMailOperationError):
            await client.post(f"{GRAPH}/me/messages/AAMkAD/send")
        with pytest.raises(ForbiddenMailOperationError):
            await client.post(f"{GRAPH}/me/sendMail", json={"message": {}})
        assert reached == []

        draft = await client.post(f"{GRAPH}/me/messages", json={"subject": "Utkast"})
        assert draft.status_code == 202
        assert reached == [f"{GRAPH}/me/messages"]


async def test_extra_request_hooks_still_run_after_the_guard() -> None:
    seen: list[str] = []

    async def log(request: httpx.Request) -> None:
        seen.append(request.url.path)

    client = mail_http_client(
        transport=httpx.MockTransport(lambda r: httpx.Response(200)),
        event_hooks={"request": [log]},
    )
    async with client:
        await client.get(f"{GRAPH}/me/messages")
        with pytest.raises(ForbiddenMailOperationError):
            await client.post(f"{GRAPH}/me/sendMail")
    assert seen == ["/v1.0/me/messages"]
