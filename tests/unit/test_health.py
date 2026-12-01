import httpx
import pytest

from crm import __version__
from crm.main import create_app
from crm.security.csrf import CSRF_HEADER


class FakeDatabase:
    def __init__(self, ok: bool) -> None:
        self.ok = ok

    async def ping(self) -> bool:
        return self.ok


async def _get(path: str, *, db_ok: bool | None = None) -> httpx.Response:
    app = create_app()
    if db_ok is not None:
        app.state.db = FakeDatabase(db_ok)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        headers=CSRF_HEADER, transport=transport, base_url="http://test"
    ) as c:
        return await c.get(path)


async def test_health_ok_when_database_answers() -> None:
    response = await _get("/api/health", db_ok=True)

    # The queue is not open without the lifespan: Redis counts as down (#105), so the
    # status is degraded but the answer is still 200.
    assert response.status_code == 200
    assert response.json() == {
        "status": "degraded",
        "version": __version__,
        "db": "ok",
        "redis": "error",
        "worker": "unknown",
    }
    assert response.headers["cache-control"] == "no-store"


async def test_health_degraded_without_details_when_database_fails() -> None:
    response = await _get("/api/health", db_ok=False)

    assert response.status_code == 503
    assert response.json() == {
        "status": "degraded",
        "version": __version__,
        "db": "error",
        "redis": "error",
        "worker": "unknown",
    }


async def test_health_degraded_when_pool_is_not_open() -> None:
    # No lifespan ran, so the real pool is closed: health must report, not crash.
    response = await _get("/api/health")

    assert response.status_code == 503
    assert response.json()["db"] == "error"


@pytest.mark.parametrize(
    ("app_env", "expected"), [("development", 200), ("test", 404), ("staging", 404)]
)
async def test_docs_only_in_development(
    monkeypatch: pytest.MonkeyPatch, app_env: str, expected: int
) -> None:
    monkeypatch.setenv("APP_ENV", app_env)
    response = await _get("/api/docs")

    assert response.status_code == expected
