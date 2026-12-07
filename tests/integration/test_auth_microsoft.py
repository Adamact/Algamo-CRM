"""Sign in with Microsoft (#7) end to end, with Microsoft replaced by httpx.MockTransport.

`FakeMicrosoft` serves the token endpoint and the JWKS and mints RS256 ID tokens with a
throwaway key. Users are fictional (`*.example.test`).
"""

import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from jwt.algorithms import RSAAlgorithm
from psycopg import sql

from crm.auth.microsoft import LOGIN_HOST, PERSONAL_TENANT_ID, MicrosoftClient
from crm.auth.oauth_state import COOKIE_NAME
from crm.auth.sessions import DEV_COOKIE_NAME
from crm.core import clock
from crm.core.config import get_settings
from crm.main import create_app
from crm.security.csrf import CSRF_HEADER

from .conftest import AppConnection, HarnessDatabase

pytestmark = pytest.mark.integration

CLIENT_ID = "00000000-0000-4000-8000-0000000c11e7"
WORK_TENANT = "11111111-2222-4333-8444-555555555555"
# Recognizable values: no table may contain them after a sign-in.
ACCESS_TOKEN = "fake-access-token-must-not-be-stored"  # noqa: S105
REFRESH_TOKEN = "fake-refresh-token-must-not-be-stored"  # noqa: S105


@dataclass
class FakeMicrosoft:
    """Token endpoint + JWKS. `claims` are merged into the next ID token."""

    key: rsa.RSAPrivateKey = field(
        default_factory=lambda: rsa.generate_private_key(public_exponent=65537, key_size=2048)
    )
    kid: str = "test-kid"
    claims: dict[str, Any] = field(default_factory=dict)
    token_requests: list[dict[str, str]] = field(default_factory=list)
    nonce: str = ""

    def id_token(self) -> str:
        now = int(time.time())
        tid = str(self.claims.get("tid", WORK_TENANT))
        payload = {
            "aud": CLIENT_ID,
            "iss": f"{LOGIN_HOST}/{tid}/v2.0",
            "iat": now,
            "nbf": now,
            "exp": now + 3600,
            "tid": tid,
            "oid": "oid-anna",
            "nonce": self.nonce,
            **self.claims,
        }
        payload = {k: v for k, v in payload.items() if v is not None}
        return jwt.encode(payload, self.key, algorithm="RS256", headers={"kid": self.kid})

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/oauth2/v2.0/token"):
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            self.token_requests.append(form)
            return httpx.Response(
                200,
                json={
                    "token_type": "Bearer",
                    "id_token": self.id_token(),
                    "access_token": ACCESS_TOKEN,
                    "refresh_token": REFRESH_TOKEN,
                },
            )
        if request.url.path.endswith("/discovery/v2.0/keys"):
            jwk = RSAAlgorithm.to_jwk(self.key.public_key(), as_dict=True)
            return httpx.Response(200, json={"keys": [{**jwk, "kid": self.kid, "use": "sig"}]})
        return httpx.Response(404)


@pytest.fixture
def fake() -> FakeMicrosoft:
    return FakeMicrosoft()


@pytest.fixture
async def ms_app(
    test_database: HarnessDatabase, monkeypatch: pytest.MonkeyPatch, fake: FakeMicrosoft
) -> AsyncIterator[FastAPI]:
    monkeypatch.setenv("DATABASE_URL", test_database.app_url)
    monkeypatch.setenv("MIGRATION_DATABASE_URL", test_database.owner_url)
    monkeypatch.setenv("MICROSOFT_CLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("MICROSOFT_CLIENT_SECRET", "dummy")
    get_settings.cache_clear()
    application = create_app()
    application.state.microsoft = MicrosoftClient(
        application.state.settings, transport=httpx.MockTransport(fake.handler)
    )
    application.state.rate_limit_namespace = f"crm:test:{uuid.uuid4().hex}"
    async with application.router.lifespan_context(application):
        yield application


@pytest.fixture
async def client(ms_app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=ms_app)
    async with httpx.AsyncClient(
        headers=CSRF_HEADER, transport=transport, base_url="http://localhost:5173"
    ) as c:
        yield c


@pytest.fixture
async def user(owner_conn: AppConnection) -> AsyncIterator[dict[str, Any]]:
    """An active fictional user; the email is unique per test."""
    email = f"anna.{uuid.uuid4().hex[:8]}@example.test"
    cur = await owner_conn.execute(
        "insert into users (email, display_name) values (%s, 'Anna Testsson') returning id",
        (email,),
    )
    row = await cur.fetchone()
    assert row is not None
    yield {"id": row["id"], "email": email}
    await owner_conn.execute("delete from user_identities where user_id = %s", (row["id"],))
    await owner_conn.execute("delete from user_sessions where user_id = %s", (row["id"],))
    await owner_conn.execute("delete from users where id = %s", (row["id"],))


async def _start(client: httpx.AsyncClient, fake: FakeMicrosoft, return_to: str = "/companies"):
    response = await client.get("/api/auth/microsoft/start", params={"return_to": return_to})
    assert response.status_code == 302
    query = {k: v[0] for k, v in parse_qs(urlsplit(response.headers["location"]).query).items()}
    fake.nonce = query["nonce"]
    return query


async def _callback(client: httpx.AsyncClient, state: str, **params: str) -> httpx.Response:
    return await client.get(
        "/api/auth/microsoft/callback", params={"code": "auth-code", "state": state, **params}
    )


def _location(response: httpx.Response) -> str:
    assert response.status_code == 302
    return response.headers["location"]


async def _identities(conn: AppConnection, user_id: object) -> list[dict[str, Any]]:
    cur = await conn.execute(
        "select tenant_id, object_id, email_at_link from user_identities where user_id = %s",
        (user_id,),
    )
    return list(await cur.fetchall())


async def test_start_redirects_to_microsoft_with_pkce_and_sets_flow_cookie(
    client: httpx.AsyncClient, fake: FakeMicrosoft
) -> None:
    response = await client.get("/api/auth/microsoft/start", params={"return_to": "/companies"})

    location = urlsplit(_location(response))
    query = {k: v[0] for k, v in parse_qs(location.query).items()}
    assert f"{location.scheme}://{location.netloc}" == LOGIN_HOST
    assert query["scope"] == "openid profile email User.Read"
    assert query["code_challenge_method"] == "S256"
    assert query["state"] and query["nonce"] and query["code_challenge"]
    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f"{COOKIE_NAME}=")
    assert "HttpOnly" in cookie and "Path=/api/auth/microsoft" in cookie


async def test_verified_email_links_identity_and_signs_in(
    client: httpx.AsyncClient,
    fake: FakeMicrosoft,
    user: dict[str, Any],
    owner_conn: AppConnection,
) -> None:
    query = await _start(client, fake)
    fake.claims = {"email": user["email"].upper(), "xms_edov": True}

    response = await _callback(client, query["state"])

    assert _location(response) == "/companies"
    assert client.cookies.get(DEV_COOKIE_NAME)
    session = await client.get("/api/auth/session")
    assert session.status_code == 200
    assert session.json()["user"]["id"] == str(user["id"])
    # The PKCE verifier went to the token endpoint.
    assert fake.token_requests[-1]["code_verifier"]
    assert fake.token_requests[-1]["grant_type"] == "authorization_code"
    assert await _identities(owner_conn, user["id"]) == [
        {"tenant_id": WORK_TENANT, "object_id": "oid-anna", "email_at_link": user["email"]}
    ]


async def test_second_sign_in_reuses_the_identity(
    client: httpx.AsyncClient,
    fake: FakeMicrosoft,
    user: dict[str, Any],
    owner_conn: AppConnection,
) -> None:
    for email in (user["email"], user["email"].title()):
        query = await _start(client, fake)
        fake.claims = {"email": email, "xms_edov": True}
        assert _location(await _callback(client, query["state"])) == "/companies"

    assert len(await _identities(owner_conn, user["id"])) == 1
    cur = await owner_conn.execute(
        "select count(*) as n from users where email = %s", (user["email"],)
    )
    assert (await cur.fetchone()) == {"n": 1}


async def test_known_identity_signs_in_even_without_email_claim(
    client: httpx.AsyncClient, fake: FakeMicrosoft, user: dict[str, Any]
) -> None:
    query = await _start(client, fake)
    fake.claims = {"email": user["email"], "xms_edov": True}
    await _callback(client, query["state"])

    query = await _start(client, fake)
    fake.claims = {"email": None}
    assert _location(await _callback(client, query["state"])) == "/companies"


async def test_replayed_state_is_rejected(
    client: httpx.AsyncClient, fake: FakeMicrosoft, user: dict[str, Any]
) -> None:
    query = await _start(client, fake)
    fake.claims = {"email": user["email"], "xms_edov": True}
    assert _location(await _callback(client, query["state"])) == "/companies"
    # The browser still has a flow cookie for the replay.
    client.cookies.set(COOKIE_NAME, query["nonce"], path="/api/auth/microsoft")

    assert _location(await _callback(client, query["state"])) == "/login?error=state_invalid"


async def test_expired_state_is_rejected(
    client: httpx.AsyncClient, fake: FakeMicrosoft, user: dict[str, Any]
) -> None:
    query = await _start(client, fake)
    fake.claims = {"email": user["email"], "xms_edov": True}

    with clock.freeze(clock.now() + timedelta(minutes=10, seconds=1)):
        response = await _callback(client, query["state"])

    assert _location(response) == "/login?error=state_invalid"


async def test_tampered_state_is_rejected(
    client: httpx.AsyncClient, fake: FakeMicrosoft, user: dict[str, Any]
) -> None:
    query = await _start(client, fake)
    fake.claims = {"email": user["email"], "xms_edov": True}
    body, signature = query["state"].split(".")
    # A character in the middle carries only signature bits (the last one also has
    # padding bits; test_oauth_state covers that one).
    middle = len(signature) // 2
    flipped = (
        signature[:middle] + ("A" if signature[middle] != "A" else "B") + signature[middle + 1 :]
    )

    assert _location(await _callback(client, f"{body}.{flipped}")) == "/login?error=state_invalid"
    assert fake.token_requests == []


async def test_callback_without_flow_cookie_is_rejected(
    client: httpx.AsyncClient, fake: FakeMicrosoft, user: dict[str, Any]
) -> None:
    query = await _start(client, fake)
    fake.claims = {"email": user["email"], "xms_edov": True}
    client.cookies.clear()

    assert _location(await _callback(client, query["state"])) == "/login?error=state_invalid"
    assert fake.token_requests == []


async def test_unverified_email_is_denied(
    client: httpx.AsyncClient,
    fake: FakeMicrosoft,
    user: dict[str, Any],
    owner_conn: AppConnection,
) -> None:
    query = await _start(client, fake)
    fake.claims = {"email": user["email"], "xms_edov": False}

    assert _location(await _callback(client, query["state"])) == "/login?error=unverified_email"
    assert await _identities(owner_conn, user["id"]) == []
    assert not client.cookies.get(DEV_COOKIE_NAME)


async def test_preferred_username_alone_is_never_used(
    client: httpx.AsyncClient,
    fake: FakeMicrosoft,
    user: dict[str, Any],
    owner_conn: AppConnection,
) -> None:
    query = await _start(client, fake)
    fake.claims = {"email": None, "preferred_username": user["email"], "xms_edov": True}

    assert _location(await _callback(client, query["state"])) == "/login?error=unverified_email"
    assert await _identities(owner_conn, user["id"]) == []


async def test_personal_account_without_xms_edov_is_linked(
    client: httpx.AsyncClient,
    fake: FakeMicrosoft,
    user: dict[str, Any],
    owner_conn: AppConnection,
) -> None:
    query = await _start(client, fake)
    fake.claims = {"tid": PERSONAL_TENANT_ID, "oid": "oid-personal", "email": user["email"]}

    assert _location(await _callback(client, query["state"])) == "/companies"
    identities = await _identities(owner_conn, user["id"])
    assert [(i["tenant_id"], i["object_id"]) for i in identities] == [
        (PERSONAL_TENANT_ID, "oid-personal")
    ]


async def test_verified_email_without_crm_user_is_denied_and_creates_nothing(
    client: httpx.AsyncClient, fake: FakeMicrosoft, owner_conn: AppConnection
) -> None:
    email = f"nobody.{uuid.uuid4().hex[:8]}@example.test"
    query = await _start(client, fake)
    fake.claims = {"email": email, "xms_edov": True, "oid": f"oid-{uuid.uuid4().hex}"}

    assert _location(await _callback(client, query["state"])) == "/login?error=no_account"
    cur = await owner_conn.execute("select count(*) as n from users where email = %s", (email,))
    assert (await cur.fetchone()) == {"n": 0}
    cur = await owner_conn.execute(
        "select count(*) as n from user_identities where object_id = %s", (fake.claims["oid"],)
    )
    assert (await cur.fetchone()) == {"n": 0}


async def test_inactive_user_is_denied(
    client: httpx.AsyncClient,
    fake: FakeMicrosoft,
    user: dict[str, Any],
    owner_conn: AppConnection,
) -> None:
    await owner_conn.execute("update users set is_active = false where id = %s", (user["id"],))
    query = await _start(client, fake)
    fake.claims = {"email": user["email"], "xms_edov": True}

    assert _location(await _callback(client, query["state"])) == "/login?error=inactive"


@pytest.mark.parametrize(
    "claims",
    [
        {"nonce": "another-nonce"},
        {"aud": "00000000-0000-4000-8000-00000000dead"},
        {"iss": f"{LOGIN_HOST}/{PERSONAL_TENANT_ID}/v2.0"},  # issuer of another tenant
        {"exp": int(time.time()) - 3600},
    ],
)
async def test_invalid_id_token_is_rejected(
    client: httpx.AsyncClient,
    fake: FakeMicrosoft,
    user: dict[str, Any],
    claims: dict[str, Any],
) -> None:
    query = await _start(client, fake)
    fake.claims = {"email": user["email"], "xms_edov": True, **claims}

    assert _location(await _callback(client, query["state"])) == "/login?error=microsoft_failed"


async def test_id_token_signed_with_another_key_is_rejected(
    client: httpx.AsyncClient, fake: FakeMicrosoft, user: dict[str, Any]
) -> None:
    query = await _start(client, fake)
    fake.claims = {"email": user["email"], "xms_edov": True}
    original = fake.id_token
    other = FakeMicrosoft(kid=fake.kid, nonce=fake.nonce, claims=fake.claims)
    fake.id_token = other.id_token  # type: ignore[method-assign]
    try:
        response = await _callback(client, query["state"])
    finally:
        fake.id_token = original  # type: ignore[method-assign]

    assert _location(response) == "/login?error=microsoft_failed"


@pytest.mark.parametrize("return_to", ["https://evil.example", "//evil.example", "/\\evil"])
async def test_foreign_return_to_ends_at_root(
    client: httpx.AsyncClient, fake: FakeMicrosoft, user: dict[str, Any], return_to: str
) -> None:
    query = await _start(client, fake, return_to=return_to)
    fake.claims = {"email": user["email"], "xms_edov": True}

    assert _location(await _callback(client, query["state"])) == "/"


async def test_consent_error_from_microsoft_maps_to_consent_required(
    client: httpx.AsyncClient, fake: FakeMicrosoft
) -> None:
    query = await _start(client, fake)
    response = await client.get(
        "/api/auth/microsoft/callback",
        params={
            "state": query["state"],
            "error": "access_denied",
            "error_description": "AADSTS90094: admin approval required",
        },
    )

    assert _location(response) == "/login?error=consent_required"


async def test_no_access_or_refresh_token_is_stored(
    client: httpx.AsyncClient,
    fake: FakeMicrosoft,
    user: dict[str, Any],
    owner_conn: AppConnection,
) -> None:
    query = await _start(client, fake)
    fake.claims = {"email": user["email"], "xms_edov": True}
    assert _location(await _callback(client, query["state"])) == "/companies"

    cur = await owner_conn.execute(
        "select tablename from pg_tables where schemaname = 'public' order by tablename"
    )
    tables = [row["tablename"] for row in await cur.fetchall()]
    assert "user_identities" in tables and "oauth_states" in tables
    for table in tables:
        cur = await owner_conn.execute(
            sql.SQL(
                "select count(*) as n from {} t where t::text like %s or t::text like %s"
            ).format(sql.Identifier(table)),
            (f"%{ACCESS_TOKEN}%", f"%{REFRESH_TOKEN}%"),
        )
        assert (await cur.fetchone()) == {"n": 0}, table


async def test_start_without_configuration_goes_back_to_login(
    test_database: HarnessDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_URL", test_database.app_url)
    get_settings.cache_clear()
    application = create_app()
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(
            headers=CSRF_HEADER, transport=transport, base_url="http://test"
        ) as c:
            response = await c.get("/api/auth/microsoft/start")
            options = await c.get("/api/auth/options")

    assert _location(response) == "/login?error=microsoft_unavailable"
    assert options.json()["microsoft"] is False


async def test_microsoft_start_is_rate_limited_per_ip(client: httpx.AsyncClient) -> None:
    """Every start stores an OAuth state: a per-IP bucket, as nginx had (security review
    2026-12-06, finding 5)."""
    for _ in range(30):
        response = await client.get("/api/auth/microsoft/start", params={"return_to": "/"})
        assert response.status_code == 302
    refused = await client.get("/api/auth/microsoft/start", params={"return_to": "/"})
    assert refused.status_code == 429
    assert refused.json()["error"]["code"] == "rate_limited"
