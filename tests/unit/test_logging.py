import json
import logging
import uuid

import httpx
import pytest

from crm.core.config import get_settings
from crm.core.logging import configure_logging
from crm.main import create_app
from crm.security.csrf import CSRF_HEADER


def _lines(captured: str) -> list[dict]:
    return [json.loads(line) for line in captured.splitlines() if line.startswith("{")]


@pytest.fixture
def json_logs(capsys: pytest.CaptureFixture[str]):
    configure_logging(get_settings())

    def read() -> list[dict]:
        return _lines(capsys.readouterr().out)

    return read


def test_sensitive_extras_are_redacted(json_logs) -> None:
    logging.getLogger("crm.test").info(
        "sent", extra={"email": "x@example.test", "token": "abc", "name": "Åsa Öhman"}
    )

    [line] = json_logs()
    assert line["msg"] == "sent"
    assert line["email"] == "[redacted]"
    assert line["token"] == "[redacted]"  # noqa: S105
    assert line["name"] == "[redacted]"
    assert "Åsa" not in json.dumps(line, ensure_ascii=False)


def test_nested_extras_are_redacted(json_logs) -> None:
    logging.getLogger("crm.test").info("x", extra={"payload": {"phone": "070-1740605", "n": 1}})

    [line] = json_logs()
    assert line["payload"] == {"phone": "[redacted]", "n": 1}


def test_email_in_exception_is_scrubbed(json_logs) -> None:
    try:
        raise ValueError("no contact anna@norrgrossisten.example")
    except ValueError:
        logging.getLogger("crm.test").exception("failed for %s", "anna@norrgrossisten.example")

    [line] = json_logs()
    dumped = json.dumps(line)
    assert "anna@norrgrossisten.example" not in dumped
    assert line["msg"] == "failed for [email]"
    assert "no contact [email]" in line["exc"]


async def test_response_has_request_id(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/health")

    assert uuid.UUID(response.headers["X-Request-ID"])


async def test_wellformed_incoming_request_id_is_kept(client: httpx.AsyncClient) -> None:
    incoming = "0123456789abcdef0123456789abcdef"

    response = await client.get("/api/health", headers={"X-Request-ID": incoming})

    assert response.headers["X-Request-ID"] == incoming


async def test_malformed_incoming_request_id_is_replaced(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/health", headers={"X-Request-ID": "bad id\n<script>"})

    assert uuid.UUID(response.headers["X-Request-ID"])


async def test_access_log_uses_route_template_without_query(
    capsys: pytest.CaptureFixture[str],
) -> None:
    app = create_app()

    async def get_item(item_id: str) -> dict[str, str]:
        return {"id": item_id}

    app.add_api_route("/api/items/{item_id}", get_item)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        headers=CSRF_HEADER, transport=transport, base_url="http://test"
    ) as c:
        await c.get("/api/health?code=secret&state=xyz")
        await c.get("/api/items/kund-42?email=anna@norrgrossisten.example")

    out = capsys.readouterr().out
    assert "secret" not in out
    assert "xyz" not in out
    assert "kund-42" not in out
    assert "norrgrossisten" not in out
    access = [line for line in _lines(out) if line["logger"] == "crm.access"]
    assert [(a["method"], a["route"], a["status"]) for a in access] == [
        # No database in unit tests, so health reports 503 (degraded).
        ("GET", "/api/health", 503),
        ("GET", "/api/items/{item_id}", 200),
    ]
    assert all("request_id" in a and "duration_ms" in a for a in access)


async def test_unhandled_error_returns_500_with_request_id(
    capsys: pytest.CaptureFixture[str],
) -> None:
    app = create_app()

    async def boom() -> None:
        raise RuntimeError("database exploded for kalle@foretaget.example")

    app.add_api_route("/api/boom", boom)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        headers=CSRF_HEADER, transport=transport, base_url="http://test"
    ) as c:
        response = await c.get("/api/boom")

    assert response.status_code == 500
    request_id = response.headers["X-Request-ID"]
    assert response.json() == {"error": {"code": "internal_error", "request_id": request_id}}
    assert "exploded" not in response.text

    out = capsys.readouterr().out
    assert "kalle@foretaget.example" not in out
    errors = [line for line in _lines(out) if line["logger"] == "crm.error"]
    assert len(errors) == 1
    assert errors[0]["request_id"] == request_id
    assert errors[0]["route"] == "/api/boom"
    assert "RuntimeError: database exploded for [email]" in errors[0]["exc"]
    access = [line for line in _lines(out) if line["logger"] == "crm.access"]
    assert access[0]["status"] == 500
    assert access[0]["request_id"] == request_id


async def test_unmatched_route_logs_placeholder_not_path(
    capsys: pytest.CaptureFixture[str],
) -> None:
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(
        headers=CSRF_HEADER, transport=transport, base_url="http://test"
    ) as c:
        response = await c.get("/api/kunder/anna-svensson?code=secret")

    assert response.status_code == 404
    out = capsys.readouterr().out
    assert "anna-svensson" not in out
    assert "secret" not in out
    [access] = [line for line in _lines(out) if line["logger"] == "crm.access"]
    assert access["route"] == "<unmatched>"
    assert access["status"] == 404
