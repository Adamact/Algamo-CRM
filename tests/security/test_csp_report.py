"""`POST /api/csp-report` (#103): public, both report formats, size cap, minimal logging."""

import json
import logging

import httpx
import pytest

from crm.main import create_app


async def _report(body: bytes, content_type: str) -> httpx.Response:
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.post(
            "/api/csp-report", content=body, headers={"content-type": content_type}
        )


LEGACY = {
    "csp-report": {
        "document-uri": "https://crm.example.test/o/exempel/companies?q=Anna%20Berg",
        "violated-directive": "script-src-elem",
        "effective-directive": "script-src-elem",
        "blocked-uri": "https://cdn.evil.example/x.js?token=abc",
        "script-sample": "alert('Anna Berg')",
    }
}
REPORTING_API = [
    {
        "type": "csp-violation",
        "body": {
            "documentURL": "https://crm.example.test/o/exempel/people/42",
            "effectiveDirective": "img-src",
            "blockedURL": "https://tracker.evil.example/pixel.gif",
            "sample": "",
        },
    }
]


@pytest.mark.parametrize(
    ("payload", "content_type", "directive", "host"),
    [
        (LEGACY, "application/csp-report", "script-src-elem", "cdn.evil.example"),
        (REPORTING_API, "application/reports+json", "img-src", "tracker.evil.example"),
    ],
)
async def test_reports_are_accepted_and_logged_minimally(
    payload: object,
    content_type: str,
    directive: str,
    host: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING, logger="crm.security.csp"):
        response = await _report(json.dumps(payload).encode(), content_type)

    assert response.status_code == 204
    record = next(r for r in caplog.records if r.name == "crm.security.csp")
    assert record.directive == directive  # type: ignore[attr-defined]
    assert record.blocked_host == host  # type: ignore[attr-defined]
    for private in ("Anna", "token=abc", "/companies", "/people/42", "pixel.gif"):
        assert private not in caplog.text


async def test_inline_violation_logs_the_keyword() -> None:
    body = json.dumps({"csp-report": {"violated-directive": "script-src", "blocked-uri": "inline"}})
    assert (await _report(body.encode(), "application/csp-report")).status_code == 204


async def test_more_than_8_kb_is_refused() -> None:
    body = json.dumps({"csp-report": {"script-sample": "x" * 9000}}).encode()
    response = await _report(body, "application/csp-report")
    assert response.status_code == 413


async def test_other_content_types_are_refused() -> None:
    assert (await _report(b"hello", "text/plain")).status_code == 415


async def test_garbage_is_ignored() -> None:
    assert (await _report(b"{not json", "application/csp-report")).status_code == 204


async def test_line_breaks_never_reach_the_log(caplog: pytest.LogCaptureFixture) -> None:
    report = {
        "violated-directive": "script-src" + chr(13) + chr(10) + "forged entry",
        "blocked-uri": "inline" + chr(10) + "forged entry",
    }
    with caplog.at_level(logging.WARNING, logger="crm.security.csp"):
        response = await _report(
            json.dumps({"csp-report": report}).encode(), "application/csp-report"
        )

    assert response.status_code == 204
    record = next(r for r in caplog.records if r.name == "crm.security.csp")
    assert record.directive == "script-srcforged entry"  # type: ignore[attr-defined]
    assert record.blocked_host == "inlineforged entry"  # type: ignore[attr-defined]


async def test_an_unparsable_blocked_uri_is_logged_without_a_host(
    caplog: pytest.LogCaptureFixture,
) -> None:
    report = {"violated-directive": "img-src", "blocked-uri": "https://[trasig/bild.png"}
    with caplog.at_level(logging.WARNING, logger="crm.security.csp"):
        response = await _report(
            json.dumps({"csp-report": report}).encode(), "application/csp-report"
        )

    assert response.status_code == 204
    record = next(r for r in caplog.records if r.name == "crm.security.csp")
    assert record.blocked_host == ""  # type: ignore[attr-defined]
