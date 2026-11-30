import httpx
import pytest

from crm import __version__
from crm.main import create_app


async def test_health_returns_ok_and_version(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": __version__}


@pytest.mark.parametrize(
    ("app_env", "expected"), [("development", 200), ("test", 404), ("staging", 404)]
)
async def test_docs_only_in_development(
    monkeypatch: pytest.MonkeyPatch, app_env: str, expected: int
) -> None:
    monkeypatch.setenv("APP_ENV", app_env)
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        response = await c.get("/api/docs")

    assert response.status_code == expected
