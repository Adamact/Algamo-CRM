"""Runtime guards against sending email (R1, #68). Every mail provider HTTP client is built
with `mail_http_client()`, so a send request raises before any network I/O.

- `assert_no_send_scope(granted)`: the scopes a provider actually granted (a token
  response), refused if any can send.
- `assert_allowed_mail_request(method, url)`: refused if any path segment is `send`,
  `sendMail`, `reply`, `replyAll` or `forward`, which covers every Graph and Gmail call
  that sends (the list is in crm.security.forbidden_scopes). The Graph draft actions
  (`createReply`, `createReplyAll`, `createForward`) are other segments and stay allowed.
"""

from collections.abc import Iterable
from typing import Any
from urllib.parse import urlsplit

import httpx

from crm.mail.errors import ForbiddenMailOperationError, ForbiddenMailScopeError
from crm.security.forbidden_scopes import is_forbidden_scope

_SEND_SEGMENTS = frozenset({"send", "sendmail", "reply", "replyall", "forward"})


def assert_no_send_scope(granted: str | Iterable[str]) -> None:
    """Raise when a granted scope can send: anything containing "send", the full Gmail
    scope, Gmail compose/modify, or a catch-all (crm.security.forbidden_scopes)."""
    scopes = granted.split() if isinstance(granted, str) else list(granted)
    for scope in scopes:
        if "send" in scope.lower() or is_forbidden_scope(scope):
            raise ForbiddenMailScopeError(f"granted scope {scope!r} can send email (R1)")


def assert_allowed_mail_request(method: str, url: str) -> None:
    """Raise when the request would send email; any method, any provider."""
    path = urlsplit(url).path if "://" in url else url.split("?", 1)[0]
    segments = {segment.lower() for segment in path.split("/") if segment}
    if segments & _SEND_SEGMENTS:
        raise ForbiddenMailOperationError(
            f"{method.upper()} {path}: sending email is not allowed (R1)"
        )


async def _check_request(request: httpx.Request) -> None:
    assert_allowed_mail_request(request.method, str(request.url))


def mail_http_client(**kwargs: Any) -> httpx.AsyncClient:
    """An httpx.AsyncClient for mail provider APIs (Graph, later Gmail) whose request hook
    refuses send calls before anything leaves the process. Extra request hooks run after
    the guard."""
    hooks = dict(kwargs.pop("event_hooks", None) or {})
    hooks["request"] = [_check_request, *hooks.get("request", [])]
    return httpx.AsyncClient(event_hooks=hooks, **kwargs)
