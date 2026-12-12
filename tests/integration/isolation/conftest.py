"""Fixtures of the isolation suite (#20). It lives under tests/integration so it shares the
harness's per-worker database; run it alone with `pytest -m integration
tests/integration/isolation`."""

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable

import httpx
import pytest
from fastapi import FastAPI

from crm.auth import sessions
from crm.security.csrf import CSRF_HEADER
from integration.conftest import AppConnection

from .fixtures import IsolationFixtures, build

ClientFactory = Callable[[uuid.UUID], Awaitable[httpx.AsyncClient]]


@pytest.fixture
async def iso(owner_conn: AppConnection) -> AsyncIterator[IsolationFixtures]:
    fixtures, env = await build(owner_conn)
    try:
        yield fixtures
    finally:
        for cleanup in reversed(env.cleanups):
            await cleanup()


@pytest.fixture
async def client_as(app: FastAPI, app_conn: AppConnection) -> AsyncIterator[ClientFactory]:
    """`await client_as(user_id)`: an httpx client on the real app with that user's session."""
    clients: list[httpx.AsyncClient] = []

    async def make(user_id: uuid.UUID) -> httpx.AsyncClient:
        token = await sessions.create_session(app_conn, user_id, "test")
        client = httpx.AsyncClient(
            # Like a browser on the CRM's own pages: a GET that starts an OAuth flow checks
            # Sec-Fetch-Site (crm.security.csrf.navigation_problem).
            headers={**CSRF_HEADER, "Sec-Fetch-Site": "same-origin"},
            transport=httpx.ASGITransport(app=app),
            base_url="http://localhost:5173",
        )
        client.cookies.set(sessions.DEV_COOKIE_NAME, token)
        clients.append(client)
        return client

    yield make
    for client in clients:
        await client.aclose()
