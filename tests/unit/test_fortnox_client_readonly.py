"""The Fortnox client is read only and keeps to the rate limit (#129)."""

import asyncio
import json

import httpx
import pytest

from crm.integrations.fortnox.client import (
    FortnoxApiError,
    FortnoxClient,
    FortnoxWriteForbidden,
    RateLimiter,
    ReadOnlyTransport,
)


class Recorder:
    def __init__(self, *responses: httpx.Response) -> None:
        self.requests: list[httpx.Request] = []
        self._responses = list(responses)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self._responses:
            return self._responses.pop(0)
        return httpx.Response(200, json={})


def _client(recorder: Recorder, sleeps: list[float] | None = None) -> FortnoxClient:
    async def sleep(seconds: float) -> None:
        if sleeps is not None:
            sleeps.append(seconds)

    return FortnoxClient(
        "access-token",
        transport=httpx.MockTransport(recorder),
        limiter=RateLimiter(limit=1000, window=1.0),
        sleep=sleep,
    )


def test_the_client_has_no_write_methods() -> None:
    public = {name for name in dir(FortnoxClient) if not name.startswith("_")}
    assert public == {"aclose", "company_information", "get", "paginate"}


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
async def test_every_other_method_is_refused_before_anything_is_sent(method: str) -> None:
    recorder = Recorder()
    transport = ReadOnlyTransport(httpx.MockTransport(recorder))
    async with httpx.AsyncClient(transport=transport, base_url="https://api.fortnox.se") as http:
        with pytest.raises(FortnoxWriteForbidden):
            await http.request(method, "/3/customers", json={"Customer": {"Name": "X"}})
    assert recorder.requests == []


async def test_the_client_refuses_writes_even_through_its_own_http_client() -> None:
    recorder = Recorder()
    client = _client(recorder)
    with pytest.raises(FortnoxWriteForbidden):
        await client._client.post("/3/invoices", json={})
    await client.aclose()
    assert recorder.requests == []


async def test_a_get_sends_the_bearer_token_and_returns_the_body() -> None:
    recorder = Recorder(
        httpx.Response(
            200,
            json={
                "CompanyInformation": {
                    "CompanyName": "Exempel AB",
                    "OrganizationNumber": "556000-0000",
                }
            },
        )
    )
    async with _client(recorder) as fortnox:
        info = await fortnox.company_information()
    assert info["CompanyName"] == "Exempel AB"
    (request,) = recorder.requests
    assert request.method == "GET"
    assert str(request.url) == "https://api.fortnox.se/3/companyinformation"
    assert request.headers["Authorization"] == "Bearer access-token"


async def test_429_is_retried_with_retry_after_or_backoff() -> None:
    recorder = Recorder(
        httpx.Response(429, headers={"Retry-After": "3"}),
        httpx.Response(429),
        httpx.Response(200, json={"ok": True}),
    )
    sleeps: list[float] = []
    async with _client(recorder, sleeps) as fortnox:
        assert await fortnox.get("/3/customers") == {"ok": True}
    assert len(recorder.requests) == 3
    assert sleeps == [3.0, 2.0]


async def test_429_gives_up_after_the_last_retry() -> None:
    recorder = Recorder(*[httpx.Response(429) for _ in range(10)])
    async with _client(recorder, []) as fortnox:
        with pytest.raises(FortnoxApiError) as raised:
            await fortnox.get("/3/customers")
    assert raised.value.code == "rate_limited"
    assert len(recorder.requests) == 5


@pytest.mark.parametrize(
    ("status", "body", "code"),
    [
        (401, {}, "unauthorized"),
        (
            403,
            {"ErrorInformation": {"error": 1, "message": "Ogiltig", "code": 2000310}},
            "unauthorized",
        ),
        (
            403,
            {"ErrorInformation": {"Error": 1, "Message": "Ej autentiserad", "Code": "2003275"}},
            "unauthorized",
        ),
        (
            403,
            {"ErrorInformation": {"error": 1, "message": "Licens saknas", "code": 2001101}},
            "forbidden",
        ),
        (404, {}, "not_found"),
        (400, {}, "rejected"),
        (503, {}, "transient"),
    ],
)
async def test_errors_become_codes(status: int, body: dict[str, object], code: str) -> None:
    recorder = Recorder(httpx.Response(status, content=json.dumps(body)))
    async with _client(recorder) as fortnox:
        with pytest.raises(FortnoxApiError) as raised:
            await fortnox.get("/3/customers")
    assert raised.value.code == code
    assert "access-token" not in str(raised.value)


async def test_paginate_follows_total_pages() -> None:
    recorder = Recorder(
        httpx.Response(
            200,
            json={
                "MetaInformation": {"@TotalPages": 2, "@CurrentPage": 1},
                "Customers": [{"CustomerNumber": "1"}],
            },
        ),
        httpx.Response(
            200,
            json={
                "MetaInformation": {"@TotalPages": 2, "@CurrentPage": 2},
                "Customers": [{"CustomerNumber": "2"}],
            },
        ),
    )
    async with _client(recorder) as fortnox:
        numbers = [c["CustomerNumber"] async for c in fortnox.paginate("/3/customers", "Customers")]
    assert numbers == ["1", "2"]
    assert [r.url.params["page"] for r in recorder.requests] == ["1", "2"]
    assert {r.url.params["limit"] for r in recorder.requests} == {"500"}


async def test_paginate_stops_without_meta_information() -> None:
    recorder = Recorder(httpx.Response(200, json={"Articles": [{"ArticleNumber": "A"}]}))
    async with _client(recorder) as fortnox:
        items = [a async for a in fortnox.paginate("/3/articles", "Articles")]
    assert items == [{"ArticleNumber": "A"}]
    assert len(recorder.requests) == 1


async def test_the_rate_limiter_waits_when_the_window_is_full() -> None:
    limiter = RateLimiter(limit=2, window=0.2)
    loop = asyncio.get_running_loop()
    start = loop.time()
    for _ in range(3):
        await limiter.acquire()
    assert loop.time() - start >= 0.15
