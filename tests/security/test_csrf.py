"""CSRF checks on state-changing /api requests (#103)."""

import logging

import httpx
import pytest

from crm.main import create_app
from crm.security.csrf import CSRF_EXEMPT, csrf_problem

OWN = "http://localhost:5173"  # APP_BASE_URL in TEST_ENV
GOOD = {"Origin": OWN, "X-CRM-Request": "1", "Sec-Fetch-Site": "same-origin"}


async def _post(path: str, headers: dict[str, str]) -> httpx.Response:
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.post(path, headers=headers, json={})


def _without(*names: str) -> dict[str, str]:
    return {k: v for k, v in GOOD.items() if k not in names}


@pytest.mark.parametrize(
    ("headers", "reason"),
    [
        (_without("Origin"), "no Origin or Referer"),
        ({**GOOD, "Origin": "https://evil.example"}, "cross-origin Origin/Referer"),
        ({**GOOD, "Origin": "http://localhost:5174"}, "cross-origin Origin/Referer"),
        ({**GOOD, "Sec-Fetch-Site": "cross-site"}, "Sec-Fetch-Site is not same-origin"),
        ({**GOOD, "Sec-Fetch-Site": "same-site"}, "Sec-Fetch-Site is not same-origin"),
        (_without("X-CRM-Request"), "missing X-CRM-Request header"),
        ({**GOOD, "X-CRM-Request": "yes"}, "missing X-CRM-Request header"),
    ],
)
async def test_unsafe_requests_failing_a_check_are_refused(
    headers: dict[str, str], reason: str, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="crm.security.csrf"):
        response = await _post("/api/auth/logout", headers)

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "csrf_failed"
    record = next(r for r in caplog.records if r.name == "crm.security.csrf")
    assert record.reason == reason  # type: ignore[attr-defined]
    # The reason is logged, never a header value.
    assert "evil.example" not in caplog.text and "same-site" not in caplog.text


@pytest.mark.parametrize("method", ["PUT", "PATCH", "DELETE"])
async def test_every_unsafe_method_is_checked(method: str) -> None:
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.request(method, "/api/auth/logout")
    assert response.status_code == 403


async def test_a_good_request_passes_the_check() -> None:
    # Passes CSRF, then fails authentication: 401, not 403 csrf_failed.
    response = await _post("/api/auth/logout", GOOD)
    assert response.status_code == 401


async def test_referer_is_the_fallback_and_sec_fetch_site_is_optional() -> None:
    headers = {"Referer": f"{OWN}/companies?x=1", "X-CRM-Request": "1"}
    assert (await _post("/api/auth/logout", headers)).status_code == 401


async def test_safe_methods_and_exempt_paths_are_not_checked() -> None:
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        assert (await client.get("/api/auth/options")).status_code == 200
        report = await client.post(
            "/api/csp-report",
            content=b'{"csp-report": {"violated-directive": "script-src"}}',
            headers={"content-type": "application/csp-report"},
        )
    assert report.status_code == 204


def test_every_exemption_names_its_validation() -> None:
    assert CSRF_EXEMPT
    for path, why in CSRF_EXEMPT.items():
        assert path.startswith("/api/") and why.strip()


def test_problem_detection_is_pure() -> None:
    good = {b"origin": OWN.encode(), b"x-crm-request": b"1"}
    assert csrf_problem(good, OWN) is None
    assert csrf_problem({**good, b"origin": b"null"}, OWN) == "cross-origin Origin/Referer"
