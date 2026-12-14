"""CSRF protection for state-changing API requests (#103), next to SameSite=Lax cookies.

A POST/PUT/PATCH/DELETE under /api must

1. come from our own origin: `Origin` (or, failing that, the origin of `Referer`) equals the
   origin of APP_BASE_URL; neither present -> refused;
2. if the browser sends `Sec-Fetch-Site`, say `same-origin`;
3. carry the custom header `X-CRM-Request: 1`, which the frontend API client sets on every
   request. No CORS middleware is configured, so another site cannot send it without a
   preflight that fails.

Otherwise: 403 `{"error": {"code": "csrf_failed"}}`, and the reason is logged without any
header value. Exemptions are listed in CSRF_EXEMPT (paths) and CSRF_EXEMPT_PREFIXES, each
naming its own validation.
"""

import logging
from typing import TYPE_CHECKING

from starlette.types import ASGIApp, Receive, Scope, Send

from crm.core.errors import ApiError
from crm.core.logging import request_id_var
from crm.core.middleware import UNSAFE_METHODS, _origin_of, _send_error

if TYPE_CHECKING:
    from starlette.requests import Request

logger = logging.getLogger("crm.security.csrf")

CUSTOM_HEADER = b"x-crm-request"
CUSTOM_HEADER_VALUE = b"1"
# What the frontend API client sends on every request (and test clients too).
CSRF_HEADER = {"X-CRM-Request": "1"}

# path -> why it is safe without the checks above.
CSRF_EXEMPT: dict[str, str] = {
    # Browsers send CSP reports themselves, without our header or a session; the endpoint
    # only logs the violated directive and the blocked host (no state, no data access).
    "/api/csp-report": "no session; logs only",
    # If the Microsoft OAuth callback ever switches to response_mode=form_post, it is
    # validated by the HMAC-signed, single-use `state` bound to the crm_oauth cookie (#7);
    # today it is a GET (response_mode=query) and never reaches this middleware.
    "/api/auth/microsoft/callback": "signed single-use OAuth state (#7)",
    # Google sign-in (#124): the same signed single-use state; a GET today.
    "/api/auth/google/callback": "signed single-use OAuth state (#124)",
    # Microsoft Graph calls these without a session or our header (#84). Each notification
    # is verified against its subscription's secret clientState; the handler only asks for
    # a sync of that mailbox.
    "/api/webhooks/graph/mail": "verified per notification by clientState (#84)",
    "/api/webhooks/graph/lifecycle": "verified per notification by clientState (#84)",
    # The Claude connector's MCP endpoint (#391): a bearer token in the Authorization
    # header, never a cookie, and read only.
    "/api/mcp": "bearer token in the Authorization header, no cookies (#391)",
}

# path prefix -> why everything under it is safe without the checks above.
CSRF_EXEMPT_PREFIXES: dict[str, str] = {
    # The public REST API (#135) never reads a cookie or a session: every request carries
    # its API key in the Authorization header, which a browser does not add on its own, so
    # a cross-site request cannot act with anyone's rights. Its routes are GET-only today
    # (an unsafe method gets its own 405).
    "/api/v1/": "API key in the Authorization header, no cookies (#135)",
    # A website's backend posts form submissions without a session; each request is
    # authenticated by its HMAC signature (#123) and can only store a submission.
    "/api/inbound/forms/": "HMAC-signed by the endpoint's secret, no session (#123)",
    # The Claude connector's OAuth endpoints (#391): called by Claude's servers, never with
    # a session; the token endpoint authenticates the client and checks PKCE, and
    # registration only stores a client. The member's consent is a separate, cookie- and
    # CSRF-protected API (/api/claude-connector/...).
    "/api/mcp/oauth/": "OAuth client authentication and PKCE, no cookies (#391)",
}


def csrf_exempt(path: str) -> bool:
    return path in CSRF_EXEMPT or any(path.startswith(p) for p in CSRF_EXEMPT_PREFIXES)


def csrf_problem(headers: dict[bytes, bytes], expected_origin: str) -> str | None:
    """Why the request fails the CSRF checks, or None. Never includes a header value."""
    source = headers.get(b"origin") or headers.get(b"referer")
    if not source:
        return "no Origin or Referer"
    if _origin_of(source.decode("latin-1")) != expected_origin:
        return "cross-origin Origin/Referer"
    fetch_site = headers.get(b"sec-fetch-site")
    if fetch_site is not None and fetch_site != b"same-origin":
        return "Sec-Fetch-Site is not same-origin"
    if headers.get(CUSTOM_HEADER) != CUSTOM_HEADER_VALUE:
        return "missing X-CRM-Request header"
    return None


# A top-level navigation the user started here or in the address bar; a cross-site page
# can cause neither.
NAVIGATION_FETCH_SITES = frozenset({b"same-origin", b"none"})


def navigation_problem(headers: dict[bytes, bytes], expected_origin: str) -> str | None:
    """Why a GET that starts something (an OAuth flow that ends by changing state) did not
    come from our own pages, or None. The middleware above only guards unsafe methods, and
    a SameSite=Lax session cookie still rides along on a cross-site top-level navigation.

    Browsers send `Sec-Fetch-Site` on navigations; without it, `Origin` or `Referer`
    (Referrer-Policy strict-origin-when-cross-origin keeps it same-origin) must be ours.
    """
    fetch_site = headers.get(b"sec-fetch-site")
    if fetch_site is not None:
        return None if fetch_site in NAVIGATION_FETCH_SITES else "cross-site navigation"
    source = headers.get(b"origin") or headers.get(b"referer")
    if not source or _origin_of(source.decode("latin-1")) != expected_origin:
        return "no same-origin Origin/Referer"
    return None


def require_same_origin_navigation(request: "Request", base_url: str, what: str) -> None:
    """Raise 403 `csrf_failed` unless `navigation_problem` finds nothing; logs the reason
    and `what` (a fixed label, never the path with its ids)."""
    headers = {name.lower(): value for name, value in request.headers.raw}
    problem = navigation_problem(headers, _origin_of(base_url) or "")
    if problem is not None:
        logger.warning(
            "csrf check failed", extra={"reason": problem, "method": "GET", "path": what}
        )
        raise ApiError(403, "csrf_failed")


class CsrfMiddleware:
    def __init__(self, app: ASGIApp, base_url: str) -> None:
        self.app = app
        expected = _origin_of(base_url)
        if expected is None:
            raise ValueError("APP_BASE_URL must be an absolute URL")
        self.expected = expected

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] == "http"
            and scope["method"] in UNSAFE_METHODS
            and scope["path"].startswith("/api/")
            and not csrf_exempt(scope["path"])
        ):
            problem = csrf_problem(dict(scope.get("headers", [])), self.expected)
            if problem is not None:
                logger.warning(
                    "csrf check failed",
                    extra={"reason": problem, "method": scope["method"], "path": scope["path"]},
                )
                await _send_error(send, 403, "csrf_failed", request_id_var.get())
                return
        await self.app(scope, receive, send)
