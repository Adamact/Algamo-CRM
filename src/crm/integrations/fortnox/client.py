"""The read-only Fortnox API client (#129), used by #130 (customers) and #131 (invoices).

    async with FortnoxClient(access_token) as fortnox:
        info = await fortnox.company_information()
        async for customer in fortnox.paginate("/3/customers", "Customers"):
            ...

**Read only, in code.** Fortnox's scopes allow reading and writing, so the CRM enforces
read-only itself: the client exposes GET methods only, and its transport refuses every
other method with `FortnoxWriteForbidden` *before* the request leaves the process. A unit
test (tests/unit/test_fortnox_client_readonly.py) holds this.

**Rate limit.** A sliding window per access token (RATE_LIMIT requests per RATE_WINDOW)
keeps the client under Fortnox's documented limit; a 429 is retried after `Retry-After`
(or a backoff), up to MAX_RETRIES times.

Errors carry a short code and the HTTP status, never a token or a response body.
"""

import asyncio
import time
from collections import deque
from collections.abc import AsyncIterator
from typing import Any, Self

import httpx

API_BASE = "https://api.fortnox.se"
TIMEOUT = httpx.Timeout(20.0, connect=5.0)
# Fortnox's documented limit is 25 requests per 5 seconds (300 a minute) per client and
# company, a sliding window (docs/integrations/fortnox.md, checked 2026-12-12). Stay just
# under it. 429 responses carry no documented Retry-After, hence the backoff.
RATE_LIMIT = 24
RATE_WINDOW = 5.0
MAX_RETRIES = 4
BACKOFF_SECONDS: tuple[float, ...] = (1.0, 2.0, 5.0, 10.0)
MAX_RETRY_AFTER = 60.0
# Fortnox's largest page.
PAGE_LIMIT = 500
READ_METHODS = frozenset({"GET"})


class FortnoxWriteForbidden(Exception):
    """A non-GET request reached the Fortnox transport. The CRM never writes to Fortnox."""


class FortnoxApiError(Exception):
    """`code`: `unauthorized` (401, or 403 with an authentication error code: refresh or
    connect again), `forbidden` (403 otherwise: a scope or licence is missing),
    `not_found`, `rate_limited` (429 after every retry), `transient` (network or 5xx) or
    `rejected` (another 4xx)."""

    def __init__(self, code: str, status: int | None = None) -> None:
        super().__init__(code if status is None else f"{code} ({status})")
        self.code = code
        self.status = status


class ReadOnlyTransport(httpx.AsyncBaseTransport):
    """Refuses every method but GET before anything is sent."""

    def __init__(self, inner: httpx.AsyncBaseTransport | None = None) -> None:
        self._inner = inner or httpx.AsyncHTTPTransport(retries=0)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.method.upper() not in READ_METHODS:
            raise FortnoxWriteForbidden(f"{request.method} is not allowed: Fortnox is read only")
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()


class RateLimiter:
    """At most `limit` acquisitions in any `window` seconds (sliding window)."""

    def __init__(self, limit: int = RATE_LIMIT, window: float = RATE_WINDOW) -> None:
        self._limit = limit
        self._window = window
        self._times: deque[float] = deque()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        async with self._lock:
            while True:
                now = time.monotonic()
                while self._times and now - self._times[0] >= self._window:
                    self._times.popleft()
                if len(self._times) < self._limit:
                    self._times.append(now)
                    return
                await asyncio.sleep(self._window - (now - self._times[0]))


def _retry_after(response: httpx.Response, attempt: int) -> float:
    value = response.headers.get("Retry-After", "")
    try:
        seconds = float(value)
    except ValueError:
        seconds = BACKOFF_SECONDS[min(attempt, len(BACKOFF_SECONDS) - 1)]
    return max(0.0, min(seconds, MAX_RETRY_AFTER))


# ErrorInformation codes that mean the access token is missing, wrong or expired: Fortnox
# answers those with 403 ("Failed authentication"), not 401.
AUTH_ERROR_CODES = frozenset({2000310, 2000311, 2003275})


def _fortnox_error_code(response: httpx.Response) -> int | None:
    """`ErrorInformation.code` of an error body; the guide and the OpenAPI spec disagree on
    the keys' case, so they are matched case-insensitively."""
    try:
        body = response.json()
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    info = next((v for k, v in body.items() if k.lower() == "errorinformation"), None)
    if not isinstance(info, dict):
        return None
    code = next((v for k, v in info.items() if k.lower() == "code"), None)
    try:
        return int(code) if code is not None else None
    except (TypeError, ValueError):
        return None


def _error_for(response: httpx.Response) -> FortnoxApiError:
    status = response.status_code
    if status == 401 or (status == 403 and _fortnox_error_code(response) in AUTH_ERROR_CODES):
        return FortnoxApiError("unauthorized", status)
    if status == 403:
        return FortnoxApiError("forbidden", status)
    if status == 404:
        return FortnoxApiError("not_found", status)
    if status >= 500:
        return FortnoxApiError("transient", status)
    return FortnoxApiError("rejected", status)


class FortnoxClient:
    """GET-only access to `api.fortnox.se` with one access token."""

    def __init__(
        self,
        access_token: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        limiter: RateLimiter | None = None,
        sleep: Any = asyncio.sleep,
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=API_BASE,
            transport=ReadOnlyTransport(transport),
            timeout=TIMEOUT,
            follow_redirects=False,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/json",
            },
        )
        self._limiter = limiter or RateLimiter()
        self._sleep = sleep

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """One GET, rate limited, with 429 retried; the decoded JSON object."""
        for attempt in range(MAX_RETRIES + 1):
            await self._limiter.acquire()
            try:
                response = await self._client.get(path, params=params)
            except FortnoxWriteForbidden:
                raise
            except httpx.HTTPError:
                raise FortnoxApiError("transient") from None
            if response.status_code == 429:
                if attempt == MAX_RETRIES:
                    raise FortnoxApiError("rate_limited", 429)
                await self._sleep(_retry_after(response, attempt))
                continue
            if not response.is_success:
                raise _error_for(response)
            try:
                body = response.json()
            except ValueError:
                raise FortnoxApiError("transient", response.status_code) from None
            if not isinstance(body, dict):
                raise FortnoxApiError("rejected", response.status_code)
            return body
        raise AssertionError("unreachable")  # pragma: no cover

    async def company_information(self) -> dict[str, Any]:
        """`CompanyInformation` of the connected company (name and organisation number)."""
        body = await self.get("/3/companyinformation")
        info = body.get("CompanyInformation")
        return info if isinstance(info, dict) else {}

    async def paginate(
        self, path: str, key: str, params: dict[str, Any] | None = None
    ) -> AsyncIterator[dict[str, Any]]:
        """Every item of a list resource (`/3/customers` → `Customers`), page by page,
        following `MetaInformation.@TotalPages`."""
        page = 1
        while True:
            body = await self.get(path, {**(params or {}), "page": page, "limit": PAGE_LIMIT})
            items = body.get(key)
            for item in items if isinstance(items, list) else []:
                if isinstance(item, dict):
                    yield item
            meta = body.get("MetaInformation")
            total = meta.get("@TotalPages") if isinstance(meta, dict) else None
            try:
                total_pages = int(total) if total is not None else 1
            except (TypeError, ValueError):
                total_pages = 1
            if page >= total_pages:
                return
            page += 1
