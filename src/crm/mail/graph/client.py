"""Microsoft Graph HTTP client for one mailbox (#69).

Built on `mail_http_client()` (#68), so a send call raises before any I/O. Sends
`Prefer: IdType="ImmutableId"` (message ids survive moves between folders) and honours
`Retry-After` on 429 and 503 with a bounded number of retries. Failures are logged with
status, error code and request ids only, never a body (`log_graph_error`, #105).
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from crm.core.scrub import log_graph_error
from crm.mail.guards import mail_http_client

logger = logging.getLogger("crm.mail.graph")

GRAPH_BASE = "https://graph.microsoft.com/v1.0"
TIMEOUT_SECONDS = 15.0
MAX_ATTEMPTS = 3
MAX_RETRY_AFTER_SECONDS = 30.0
RETRY_STATUSES = frozenset({429, 503})


class GraphError(Exception):
    """A Graph call failed. `code` is Graph's error code (or `http_<status>`)."""

    def __init__(self, status: int, code: str, retry_after: float | None = None) -> None:
        super().__init__(f"graph {status} {code}")
        self.status = status
        self.code = code
        # Seconds Graph asked us to wait (429/503), for the sync's `throttled_until`.
        self.retry_after = retry_after


def _retry_after(response: httpx.Response) -> float:
    try:
        return min(float(response.headers.get("Retry-After", "1")), MAX_RETRY_AFTER_SECONDS)
    except ValueError:
        return 1.0


def _requested_wait(response: httpx.Response) -> float | None:
    if response.status_code not in RETRY_STATUSES:
        return None
    try:
        return max(float(response.headers.get("Retry-After", "")), 0.0)
    except ValueError:
        return None


def _error_code(response: httpx.Response) -> str:
    try:
        payload = response.json()
        code = payload.get("error", {}).get("code") if isinstance(payload, dict) else None
    except ValueError:
        code = None
    return str(code) if code else f"http_{response.status_code}"


class GraphClient:
    def __init__(
        self,
        access_token: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._http = mail_http_client(
            base_url=GRAPH_BASE,
            transport=transport,
            timeout=TIMEOUT_SECONDS,
            follow_redirects=False,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Prefer": 'IdType="ImmutableId"',
                "Accept": "application/json",
            },
        )
        self._sleep = sleep

    async def __aenter__(self) -> "GraphClient":
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    async def request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        """The response of a successful call (2xx); GraphError otherwise."""
        for attempt in range(1, MAX_ATTEMPTS + 1):
            response = await self._http.request(method, path, **kwargs)
            if response.status_code in RETRY_STATUSES and attempt < MAX_ATTEMPTS:
                await self._sleep(_retry_after(response))
                continue
            if response.is_success:
                return response
            log_graph_error(logger, response)
            raise GraphError(
                response.status_code,
                _error_code(response),
                retry_after=_requested_wait(response),
            )
        raise AssertionError("unreachable")  # pragma: no cover

    async def get_json(
        self, path: str, *, headers: dict[str, str] | None = None, **params: str
    ) -> dict[str, Any]:
        response = await self.request("GET", path, params=params or None, headers=headers)
        payload: dict[str, Any] = response.json()
        return payload
