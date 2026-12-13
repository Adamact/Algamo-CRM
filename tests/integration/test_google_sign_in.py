"""Sign in with Google and "Öppna i Gmail" (#124) end to end, with Google replaced by
httpx.MockTransport.

`FakeGoogle` serves the token endpoint and the JWKS and mints RS256 ID tokens with a
throwaway RSA key. Users, addresses and organizations are fictional (`example.com`). The
ID tokens are a Google Workspace account on example.com (`hd`) unless a test says
otherwise: only then (or for @gmail.com) is Google authoritative for the address.
"""

import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import psycopg
import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from jwt.algorithms import RSAAlgorithm
from psycopg.rows import dict_row

from crm.auth.google import ISSUERS, JWKS_URL, TOKEN_URL, GoogleClient
from crm.auth.oauth_state import COOKIE_NAME, GOOGLE_COOKIE_PATH
from crm.auth.sessions import DEV_COOKIE_NAME
from crm.core.config import get_settings
from crm.mail.google.scopes import FORBIDDEN_GOOGLE_SCOPES, GOOGLE_SCOPE_PREFIX
from crm.main import create_app
from crm.security.csrf import CSRF_HEADER
from crm.security.forbidden_scopes import FORBIDDEN_MAIL_SCOPES
from crm.tenant import invitation_accept
from crm.tenant.invitations import hash_token

from .conftest import ADMIN_URL, AppConnection, HarnessDatabase, url_for
from .tenancy import add_member, create_org, create_user, in_context

pytestmark = pytest.mark.integration

CLIENT_ID = "1234567890-fiktiv.apps.googleusercontent.com"
# Recognizable values: no table may contain them after a sign-in.
ACCESS_TOKEN = "fake-google-access-token-must-not-be-stored"  # noqa: S105
SIGN_IN_GRANT = (
    "openid https://www.googleapis.com/auth/userinfo.email"
    " https://www.googleapis.com/auth/userinfo.profile"
)


@dataclass
class FakeGoogle:
    """Token endpoint + JWKS. `claims` are merged into the next ID token; `scope` is the
    token response's granted scopes."""

    key: rsa.RSAPrivateKey = field(
        default_factory=lambda: rsa.generate_private_key(public_exponent=65537, key_size=2048)
    )
    kid: str = "google-test-kid"
    claims: dict[str, Any] = field(default_factory=dict)
    scope: str = SIGN_IN_GRANT
    token_requests: list[dict[str, str]] = field(default_factory=list)
    nonce: str = ""

    def id_token(self) -> str:
        now = int(time.time())
        payload = {
            "aud": CLIENT_ID,
            "iss": ISSUERS[0],
            "iat": now,
            "exp": now + 3600,
            "sub": "109876543210987654321",
            "nonce": self.nonce,
            "email_verified": True,
            "hd": "example.com",
            "name": "Anna Testsson",
            **self.claims,
        }
        payload = {k: v for k, v in payload.items() if v is not None}
        return jwt.encode(payload, self.key, algorithm="RS256", headers={"kid": self.kid})

    def handler(self, request: httpx.Request) -> httpx.Response:
        if str(request.url) == TOKEN_URL:
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            self.token_requests.append(form)
            return httpx.Response(
                200,
                json={
                    "token_type": "Bearer",
                    "id_token": self.id_token(),
                    "access_token": ACCESS_TOKEN,
                    "expires_in": 3599,
                    "scope": self.scope,
                },
            )
        if str(request.url) == JWKS_URL:
            jwk = RSAAlgorithm.to_jwk(self.key.public_key(), as_dict=True)
            return httpx.Response(200, json={"keys": [{**jwk, "kid": self.kid, "use": "sig"}]})
        return httpx.Response(404)


@pytest.fixture
def fake() -> FakeGoogle:
    return FakeGoogle()


@pytest.fixture
async def google_app(
    test_database: HarnessDatabase, monkeypatch: pytest.MonkeyPatch, fake: FakeGoogle
) -> AsyncIterator[FastAPI]:
    monkeypatch.setenv("DATABASE_URL", test_database.app_url)
    monkeypatch.setenv("MIGRATION_DATABASE_URL", test_database.owner_url)
    monkeypatch.setenv("GOOGLE_CLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "fiktiv-google-hemlighet")
    # Microsoft is configured too: the two sign-ins live side by side.
    monkeypatch.setenv("MICROSOFT_CLIENT_ID", "00000000-1111-2222-3333-444444444444")
    monkeypatch.setenv("MICROSOFT_CLIENT_SECRET", "fiktiv-klienthemlighet")
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEYS", Fernet.generate_key().decode())
    monkeypatch.setenv("GDPR_SUPPRESSION_KEY", "fiktiv-nyckel-" + "x" * 32)
    get_settings.cache_clear()
    application = create_app()
    application.state.google = GoogleClient(
        application.state.settings, transport=httpx.MockTransport(fake.handler)
    )
    application.state.rate_limit_namespace = f"crm:test:{uuid.uuid4().hex}"
    async with application.router.lifespan_context(application):
        yield application


@pytest.fixture
async def client(google_app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=google_app)
    async with httpx.AsyncClient(
        headers=CSRF_HEADER, transport=transport, base_url="http://localhost:5173"
    ) as c:
        yield c


@pytest.fixture
async def user(owner_conn: AppConnection) -> AsyncIterator[dict[str, Any]]:
    """An active fictional user; the email is unique per test."""
    email = f"anna.{uuid.uuid4().hex[:8]}@example.com"
    cur = await owner_conn.execute(
        "insert into users (email, display_name) values (%s, 'Anna Testsson') returning id",
        (email,),
    )
    row = await cur.fetchone()
    assert row is not None
    yield {"id": row["id"], "email": email}
    await owner_conn.execute("delete from user_identities where user_id = %s", (row["id"],))
    await owner_conn.execute("delete from user_sessions where user_id = %s", (row["id"],))


def _sub() -> str:
    return str(uuid.uuid4().int)[:21]


async def _start(
    client: httpx.AsyncClient, fake: FakeGoogle, return_to: str = "/companies"
) -> dict[str, str]:
    response = await client.get("/api/auth/google/start", params={"return_to": return_to})
    assert response.status_code == 302
    query = {k: v[0] for k, v in parse_qs(urlsplit(response.headers["location"]).query).items()}
    fake.nonce = query["nonce"]
    return query


async def _callback(client: httpx.AsyncClient, state: str, **params: str) -> httpx.Response:
    return await client.get(
        "/api/auth/google/callback", params={"code": "auth-code", "state": state, **params}
    )


def _location(response: httpx.Response) -> str:
    assert response.status_code == 302, response.text
    return response.headers["location"]


async def _identities(conn: AppConnection, user_id: object) -> list[dict[str, Any]]:
    cur = await conn.execute(
        "select provider, tenant_id, object_id, email_at_link from user_identities"
        " where user_id = %s",
        (user_id,),
    )
    return list(await cur.fetchall())


def _platform_audit(database: str, where: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
    """Platform rows are invisible to crm_app and crm_owner (RLS): read them as superuser."""
    with psycopg.connect(url_for(ADMIN_URL, database), row_factory=dict_row) as conn:
        return conn.execute(
            "select action, metadata, outcome from audit_log where organization_id is null"  # noqa: S608
            f" and {where} order by occurred_at, id",
            params,
        ).fetchall()


# --- the authorization request ---------------------------------------------------------------


async def test_start_asks_google_for_openid_email_profile_only_with_pkce(
    client: httpx.AsyncClient, fake: FakeGoogle
) -> None:
    response = await client.get("/api/auth/google/start", params={"return_to": "/companies"})

    location = urlsplit(_location(response))
    query = {k: v[0] for k, v in parse_qs(location.query).items()}
    assert f"{location.scheme}://{location.netloc}{location.path}" == (
        "https://accounts.google.com/o/oauth2/v2/auth"
    )
    assert query["scope"] == "openid email profile"
    assert query["client_id"] == CLIENT_ID
    assert query["redirect_uri"].endswith("/api/auth/google/callback")
    assert query["code_challenge_method"] == "S256"
    assert query["access_type"] == "online"
    assert query["state"] and query["nonce"] and query["code_challenge"]
    # No Gmail scope of any kind, and none of R1's.
    assert "gmail" not in query["scope"]
    assert not set(query["scope"].split()) & (set(FORBIDDEN_MAIL_SCOPES) | FORBIDDEN_GOOGLE_SCOPES)
    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f"{COOKIE_NAME}=")
    assert "HttpOnly" in cookie and f"Path={GOOGLE_COOKIE_PATH}" in cookie


async def test_unconfigured_google_hides_the_button_and_refuses_to_start(
    test_database: HarnessDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_URL", test_database.app_url)
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    monkeypatch.delenv("GOOGLE_CLIENT_SECRET", raising=False)
    get_settings.cache_clear()
    application = create_app()
    application.state.rate_limit_namespace = f"crm:test:{uuid.uuid4().hex}"
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(
            headers=CSRF_HEADER, transport=transport, base_url="http://localhost:5173"
        ) as c:
            options = (await c.get("/api/auth/options")).json()
            start = await c.get("/api/auth/google/start")
    assert options["google"] is False
    assert _location(start) == "/login?error=google_unavailable"


# --- linking and signing in ------------------------------------------------------------------


async def test_verified_email_links_the_existing_user_signs_in_and_audits(
    client: httpx.AsyncClient,
    fake: FakeGoogle,
    user: dict[str, Any],
    owner_conn: AppConnection,
    test_database: HarnessDatabase,
) -> None:
    sub = _sub()
    query = await _start(client, fake)
    fake.claims = {"email": user["email"].upper(), "sub": sub}

    response = await _callback(client, query["state"])

    assert _location(response) == "/companies"
    session = await client.get("/api/auth/session")
    assert session.status_code == 200
    assert session.json()["user"]["id"] == str(user["id"])
    assert fake.token_requests[-1]["code_verifier"]
    assert fake.token_requests[-1]["grant_type"] == "authorization_code"
    assert await _identities(owner_conn, user["id"]) == [
        {
            "provider": "google",
            "tenant_id": "https://accounts.google.com",
            "object_id": sub,
            "email_at_link": user["email"],
        }
    ]
    cur = await owner_conn.execute(
        "select auth_method from user_sessions where user_id = %s", (user["id"],)
    )
    assert [row["auth_method"] for row in await cur.fetchall()] == ["google"]
    # Linking and the sign-in are in the audit log (platform level, no address).
    rows = _platform_audit(test_database.name, "actor_user_id = %s", (user["id"],))
    assert [(r["action"], r["metadata"], r["outcome"]) for r in rows] == [
        ("auth.identity_linked", {"user_id": str(user["id"]), "provider": "google"}, "success"),
        ("auth.signed_in", {"method": "google"}, "success"),
    ]


async def test_no_google_token_is_stored_anywhere(
    client: httpx.AsyncClient, fake: FakeGoogle, user: dict[str, Any], owner_conn: AppConnection
) -> None:
    query = await _start(client, fake)
    fake.claims = {"email": user["email"], "sub": _sub()}
    assert _location(await _callback(client, query["state"])) == "/companies"

    for table in ("user_identities", "user_sessions", "oauth_states", "audit_log"):
        cur = await owner_conn.execute(
            f"select count(*) as n from {table} t where t::text like %s",  # noqa: S608 - fixed names
            (f"%{ACCESS_TOKEN}%",),
        )
        assert (await cur.fetchone()) == {"n": 0}, table


async def test_a_second_sign_in_reuses_the_identity_even_without_an_email(
    client: httpx.AsyncClient, fake: FakeGoogle, user: dict[str, Any], owner_conn: AppConnection
) -> None:
    sub = _sub()
    query = await _start(client, fake)
    fake.claims = {"email": user["email"], "sub": sub}
    await _callback(client, query["state"])

    query = await _start(client, fake)
    fake.claims = {"email": None, "email_verified": None, "sub": sub}
    assert _location(await _callback(client, query["state"])) == "/companies"
    assert len(await _identities(owner_conn, user["id"])) == 1


@pytest.mark.parametrize("verified", [False, "false", None])
async def test_an_unverified_email_is_refused(
    client: httpx.AsyncClient,
    fake: FakeGoogle,
    user: dict[str, Any],
    owner_conn: AppConnection,
    verified: object,
) -> None:
    query = await _start(client, fake)
    fake.claims = {"email": user["email"], "email_verified": verified, "sub": _sub()}

    assert _location(await _callback(client, query["state"])) == (
        "/login?error=google_unverified_email"
    )
    assert await _identities(owner_conn, user["id"]) == []
    assert not client.cookies.get(DEV_COOKIE_NAME)


async def test_an_uninvited_address_is_refused_audited_and_creates_nothing(
    client: httpx.AsyncClient,
    fake: FakeGoogle,
    owner_conn: AppConnection,
    test_database: HarnessDatabase,
) -> None:
    email = f"ingen.inbjudan.{uuid.uuid4().hex[:8]}@example.com"
    sub = _sub()
    query = await _start(client, fake)
    fake.claims = {"email": email, "sub": sub}

    assert _location(await _callback(client, query["state"])) == "/login?error=no_invitation"
    assert not client.cookies.get(DEV_COOKIE_NAME)
    cur = await owner_conn.execute("select count(*) as n from users where email = %s", (email,))
    assert (await cur.fetchone()) == {"n": 0}
    cur = await owner_conn.execute(
        "select count(*) as n from user_identities where object_id = %s", (sub,)
    )
    assert (await cur.fetchone()) == {"n": 0}
    rows = _platform_audit(
        test_database.name,
        "action = 'auth.sign_in_failed' and metadata ->> 'reason' = 'no_invitation'",
        (),
    )
    assert rows and rows[-1]["metadata"] == {"method": "google", "reason": "no_invitation"}
    assert rows[-1]["outcome"] == "denied"
    # The refused address is not written to the audit log.
    assert email not in str([r["metadata"] for r in rows])


async def test_an_inactive_user_is_refused(
    client: httpx.AsyncClient, fake: FakeGoogle, user: dict[str, Any], owner_conn: AppConnection
) -> None:
    await owner_conn.execute("update users set is_active = false where id = %s", (user["id"],))
    query = await _start(client, fake)
    fake.claims = {"email": user["email"], "sub": _sub()}

    assert _location(await _callback(client, query["state"])) == "/login?error=google_inactive"


async def _invite(owner: AppConnection, email: str, name: str) -> tuple[uuid.UUID, str]:
    slug = f"g-{uuid.uuid4().hex[:10]}"
    org = await create_org(owner, name, slug)
    admin = await create_user(owner)
    await add_member(owner, org, admin, role="admin")
    async with in_context(owner, org_id=org):
        await owner.execute(
            "insert into invitations (organization_id, email, role, token_hash,"
            " created_by_user_id) values (%s, %s, 'member', %s, %s)",
            (org, email, hash_token(uuid.uuid4().hex), admin),
        )
    return org, slug


async def test_a_pending_invitation_creates_the_user_links_and_joins(
    client: httpx.AsyncClient, fake: FakeGoogle, owner_conn: AppConnection
) -> None:
    email = f"ny.medlem.{uuid.uuid4().hex[:8]}@example.com"
    org, slug = await _invite(owner_conn, email, "Googlebolaget")
    sub = _sub()
    query = await _start(client, fake)
    fake.claims = {"email": email, "sub": sub, "hd": "example.com"}

    response = await _callback(client, query["state"])

    assert _location(response) == f"/o/{slug}"
    assert (await client.get(f"/api/o/{slug}/context")).status_code == 200
    cur = await owner_conn.execute(
        "select u.id, u.display_name, u.password_hash, i.provider, i.object_id from users u"
        " join user_identities i on i.user_id = u.id where u.email = %s",
        (email,),
    )
    [row] = await cur.fetchall()
    assert (row["display_name"], row["password_hash"], row["provider"], row["object_id"]) == (
        "Anna Testsson",
        None,
        "google",
        sub,
    )
    async with in_context(owner_conn, org_id=org):
        cur = await owner_conn.execute(
            "select accepted_by_user_id from invitations where organization_id = %s", (org,)
        )
        assert [r["accepted_by_user_id"] for r in await cur.fetchall()] == [row["id"]]
    await owner_conn.execute("delete from user_identities where user_id = %s", (row["id"],))


async def test_a_consumer_gmail_account_with_an_invitation_joins(
    client: httpx.AsyncClient, fake: FakeGoogle, owner_conn: AppConnection
) -> None:
    # No hd: Google is authoritative for its own @gmail.com addresses.
    email = f"ny.fiktiv.{uuid.uuid4().hex[:8]}@gmail.com"
    _org, slug = await _invite(owner_conn, email, "Gmailbolaget")
    query = await _start(client, fake)
    fake.claims = {"email": email, "sub": _sub(), "hd": None}

    assert _location(await _callback(client, query["state"])) == f"/o/{slug}"
    cur = await owner_conn.execute("select id from users where email = %s", (email,))
    [row] = await cur.fetchall()
    await owner_conn.execute("delete from user_identities where user_id = %s", (row["id"],))


async def test_a_consumer_google_account_on_a_members_address_does_not_link(
    client: httpx.AsyncClient,
    fake: FakeGoogle,
    user: dict[str, Any],
    owner_conn: AppConnection,
    test_database: HarnessDatabase,
) -> None:
    """A consumer Google account registered on a member's work address (no hd, not
    @gmail.com): Google's email_verified was checked once at sign-up and proves nothing
    now. No link, no takeover of an unverified account, no session."""
    await owner_conn.execute(
        "update users set email_unverified = true, password_hash = 'fiktiv-hash' where id = %s",
        (user["id"],),
    )
    query = await _start(client, fake)
    fake.claims = {"email": user["email"], "sub": _sub(), "hd": None}

    assert _location(await _callback(client, query["state"])) == (
        "/login?error=google_unverified_domain"
    )
    assert await _identities(owner_conn, user["id"]) == []
    assert not client.cookies.get(DEV_COOKIE_NAME)
    cur = await owner_conn.execute(
        "select email_unverified, password_hash from users where id = %s", (user["id"],)
    )
    assert await cur.fetchone() == {"email_unverified": True, "password_hash": "fiktiv-hash"}
    rows = _platform_audit(
        test_database.name,
        "action = 'auth.sign_in_failed' and metadata ->> 'reason' = 'unverified_domain'",
        (),
    )
    assert rows and rows[-1]["metadata"] == {"method": "google", "reason": "unverified_domain"}


async def test_a_consumer_google_account_cannot_take_an_invitation_to_an_outside_address(
    client: httpx.AsyncClient, fake: FakeGoogle, owner_conn: AppConnection
) -> None:
    email = f"inbjuden.{uuid.uuid4().hex[:8]}@example.com"
    await _invite(owner_conn, email, "Konsument AB")
    query = await _start(client, fake)
    fake.claims = {"email": email, "sub": _sub(), "hd": None}

    assert _location(await _callback(client, query["state"])) == (
        "/login?error=google_unverified_domain"
    )
    cur = await owner_conn.execute("select count(*) as n from users where email = %s", (email,))
    assert (await cur.fetchone()) == {"n": 0}


async def test_an_invitation_revoked_before_it_is_accepted_gives_no_session(
    client: httpx.AsyncClient,
    fake: FakeGoogle,
    owner_conn: AppConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    email = f"sen.{uuid.uuid4().hex[:8]}@example.com"
    org, _slug = await _invite(owner_conn, email, "Hann inte AB")
    found = invitation_accept.pending_for_email

    async def found_then_revoked(conn: Any, address: str) -> list[Any]:
        invitations = await found(conn, address)
        # The admin revokes it between the lookup and the accept.
        async with in_context(owner_conn, org_id=org):
            await owner_conn.execute(
                "update invitations set revoked_at = now() where organization_id = %s", (org,)
            )
        return invitations

    monkeypatch.setattr(invitation_accept, "pending_for_email", found_then_revoked)
    query = await _start(client, fake)
    fake.claims = {"email": email, "sub": _sub()}

    assert _location(await _callback(client, query["state"])) == "/login?error=no_invitation"
    assert not client.cookies.get(DEV_COOKIE_NAME)
    cur = await owner_conn.execute(
        "select u.id, count(s.id) as sessions from users u"
        " left join user_sessions s on s.user_id = u.id where u.email = %s group by u.id",
        (email,),
    )
    [row] = await cur.fetchall()
    assert row["sessions"] == 0
    async with in_context(owner_conn, org_id=org):
        cur = await owner_conn.execute(
            "select count(*) as n from memberships where organization_id = %s and user_id = %s",
            (org, row["id"]),
        )
        assert await cur.fetchone() == {"n": 0}
    await owner_conn.execute("delete from user_identities where user_id = %s", (row["id"],))


async def test_an_invitation_to_another_address_does_not_let_anyone_in(
    client: httpx.AsyncClient, fake: FakeGoogle, owner_conn: AppConnection
) -> None:
    await _invite(owner_conn, f"inbjuden.{uuid.uuid4().hex[:8]}@example.com", "Annat AB")
    query = await _start(client, fake)
    fake.claims = {"email": f"nagon.annan.{uuid.uuid4().hex[:8]}@example.com", "sub": _sub()}

    assert _location(await _callback(client, query["state"])) == "/login?error=no_invitation"


# --- state, nonce and ID token -----------------------------------------------------------------


async def test_a_replayed_state_is_rejected(
    client: httpx.AsyncClient, fake: FakeGoogle, user: dict[str, Any]
) -> None:
    query = await _start(client, fake)
    fake.claims = {"email": user["email"], "sub": _sub()}
    assert _location(await _callback(client, query["state"])) == "/companies"
    client.cookies.set(COOKIE_NAME, query["nonce"], path=GOOGLE_COOKIE_PATH)

    assert _location(await _callback(client, query["state"])) == (
        "/login?error=google_state_invalid"
    )
    assert len(fake.token_requests) == 1


async def test_a_tampered_state_is_rejected_before_google_is_called(
    client: httpx.AsyncClient, fake: FakeGoogle, user: dict[str, Any]
) -> None:
    query = await _start(client, fake)
    fake.claims = {"email": user["email"], "sub": _sub()}
    body, signature = query["state"].split(".")
    middle = len(signature) // 2
    flipped = (
        signature[:middle] + ("A" if signature[middle] != "A" else "B") + signature[middle + 1 :]
    )

    assert _location(await _callback(client, f"{body}.{flipped}")) == (
        "/login?error=google_state_invalid"
    )
    assert fake.token_requests == []


async def test_a_state_without_the_flow_cookie_is_rejected(
    client: httpx.AsyncClient, fake: FakeGoogle, user: dict[str, Any]
) -> None:
    query = await _start(client, fake)
    client.cookies.clear()

    assert _location(await _callback(client, query["state"])) == (
        "/login?error=google_state_invalid"
    )
    assert fake.token_requests == []


async def test_a_microsoft_state_is_not_accepted_by_the_google_callback(
    client: httpx.AsyncClient, fake: FakeGoogle, user: dict[str, Any]
) -> None:
    # A Google state on the Microsoft callback is refused there for the same reason
    # (purpose `sign_in` vs `google_sign_in`); here, the other way round.
    response = await client.get("/api/auth/microsoft/start")
    assert response.status_code == 302
    assert urlsplit(response.headers["location"]).hostname == "login.microsoftonline.com"
    state = parse_qs(urlsplit(response.headers["location"]).query)["state"][0]
    assert _location(await _callback(client, state)) == "/login?error=google_state_invalid"


@pytest.mark.parametrize(
    "claims",
    [
        {"nonce": "another-nonce"},
        {"aud": "another-client.apps.googleusercontent.com"},
        {"iss": "https://accounts.example.com"},
        {"exp": int(time.time()) - 3600},
    ],
)
async def test_an_invalid_id_token_is_rejected(
    client: httpx.AsyncClient, fake: FakeGoogle, user: dict[str, Any], claims: dict[str, Any]
) -> None:
    query = await _start(client, fake)
    fake.claims = {"email": user["email"], "sub": _sub(), **claims}

    assert _location(await _callback(client, query["state"])) == "/login?error=google_failed"


async def test_the_short_issuer_form_is_accepted(
    client: httpx.AsyncClient, fake: FakeGoogle, user: dict[str, Any]
) -> None:
    query = await _start(client, fake)
    fake.claims = {"email": user["email"], "sub": _sub(), "iss": "accounts.google.com"}

    assert _location(await _callback(client, query["state"])) == "/companies"


async def test_an_id_token_signed_with_another_key_is_rejected(
    client: httpx.AsyncClient, fake: FakeGoogle, user: dict[str, Any]
) -> None:
    query = await _start(client, fake)
    other = FakeGoogle(kid=fake.kid, nonce=fake.nonce, claims={"email": user["email"]})
    fake.id_token = other.id_token  # type: ignore[method-assign]

    assert _location(await _callback(client, query["state"])) == "/login?error=google_failed"


@pytest.mark.parametrize(
    "extra",
    # Every send-capable and restricted Gmail scope, and one merely outside the policy.
    [*sorted(FORBIDDEN_GOOGLE_SCOPES), GOOGLE_SCOPE_PREFIX + "drive.readonly"],
)
async def test_a_grant_beyond_the_sign_in_scopes_is_refused(
    client: httpx.AsyncClient, fake: FakeGoogle, user: dict[str, Any], extra: str
) -> None:
    query = await _start(client, fake)
    fake.claims = {"email": user["email"], "sub": _sub()}
    fake.scope = f"{SIGN_IN_GRANT} {extra}"

    assert _location(await _callback(client, query["state"])) == "/login?error=google_failed"
    assert not client.cookies.get(DEV_COOKIE_NAME)


async def test_google_access_denied_maps_to_a_generic_message(
    client: httpx.AsyncClient, fake: FakeGoogle
) -> None:
    query = await _start(client, fake)
    response = await client.get(
        "/api/auth/google/callback", params={"state": query["state"], "error": "access_denied"}
    )
    assert _location(response) == "/login?error=google_denied"


@pytest.mark.parametrize("return_to", ["https://evil.example", "//evil.example", "/\\evil"])
async def test_a_foreign_return_to_ends_at_root(
    client: httpx.AsyncClient, fake: FakeGoogle, user: dict[str, Any], return_to: str
) -> None:
    query = await _start(client, fake, return_to=return_to)
    fake.claims = {"email": user["email"], "sub": _sub()}

    assert _location(await _callback(client, query["state"])) == "/"


# --- Öppna i Gmail for a Google user in two organizations ---------------------------------------


async def _contact(owner: AppConnection, org: uuid.UUID, first: str, address: str) -> uuid.UUID:
    async with in_context(owner, org_id=org):
        cur = await owner.execute(
            "insert into people (organization_id, first_name, last_name, outreach_status)"
            " values (%s, %s, 'Öberg', 'not_contacted') returning id",
            (org, first),
        )
        row = await cur.fetchone()
        assert row is not None
        await owner.execute(
            "insert into person_emails (organization_id, person_id, email, is_primary)"
            " values (%s, %s, %s, true)",
            (org, row["id"], address),
        )
    return row["id"]


async def test_a_google_user_in_two_organizations_drafts_only_in_the_active_one(
    client: httpx.AsyncClient, fake: FakeGoogle, user: dict[str, Any], owner_conn: AppConnection
) -> None:
    tag = uuid.uuid4().hex[:8]
    slug_a, slug_b = f"ga-{tag}", f"gb-{tag}"
    org_a = await create_org(owner_conn, "Gmail A AB", slug_a)
    org_b = await create_org(owner_conn, "Gmail B AB", slug_b)
    await add_member(owner_conn, org_a, user["id"])
    await add_member(owner_conn, org_b, user["id"])
    asa_a = await _contact(owner_conn, org_a, "Åsa", f"asa.{tag}@example.com")
    asa_b = await _contact(owner_conn, org_b, "Åsa", f"asa.{tag}@b.example.com")

    # One Google login for both organizations.
    query = await _start(client, fake)
    fake.claims = {"email": user["email"], "sub": _sub()}
    assert _location(await _callback(client, query["state"])) == "/companies"
    headers = {"Origin": get_settings().app_base_url}
    base_a, base_b = f"/api/o/{slug_a}", f"/api/o/{slug_b}"

    # Signed in with Google: Gmail is the default way to open drafts, in both.
    compose_a = await client.get(f"{base_a}/mail/compose/{asa_a}")
    assert compose_a.status_code == 200, compose_a.text
    assert compose_a.json()["default_open_method"] == "gmail"
    assert (await client.get(f"{base_b}/mail/preferences")).json() == {
        "default_open_method": "gmail"
    }

    draft_id = str(uuid.uuid4())
    made = await client.post(
        f"{base_a}/mail/drafts",
        headers=headers,
        json={
            "draft_id": draft_id,
            "contact_id": str(asa_a),
            "to": [f"asa.{tag}@example.com"],
            "cc": [],
            "subject": "Hej Åsa",
            "body_text": "Hej Åsa,\n\nVänliga hälsningar",
            "open_method": "gmail",
        },
    )
    assert made.status_code in (200, 201), made.text
    answer = made.json()
    assert answer["open_method"] == "gmail" and answer["status"] == "created"
    assert answer["gmail_body_in_url"] is True
    assert answer["gmail_subject_in_url"] is True
    assert answer["gmail_missing_recipients"] == []
    gmail = parse_qs(urlsplit(answer["gmail_url"]).query)
    assert answer["gmail_url"].startswith("https://mail.google.com/mail/?view=cm&")
    assert gmail["authuser"] == [user["email"]]
    assert gmail["to"] == [f"asa.{tag}@example.com"]
    assert gmail["su"] == ["Hej Åsa"]
    assert gmail["body"] == ["Hej Åsa,\n\nVänliga hälsningar"]
    assert "%C3%85sa" in answer["gmail_url"]

    # Organization B's contact, through A: it does not exist there.
    other = await client.post(
        f"{base_a}/mail/drafts",
        headers=headers,
        json={
            "draft_id": str(uuid.uuid4()),
            "contact_id": str(asa_b),
            "to": [f"asa.{tag}@b.example.com"],
            "cc": [],
            "subject": "Hej",
            "body_text": "Hej",
            "open_method": "gmail",
        },
    )
    assert other.status_code == 404
    assert (await client.get(f"{base_a}/mail/compose/{asa_b}")).status_code == 404
    # B's lists know nothing of A's draft; A's draft cannot be marked sent through B.
    drafts_b = (await client.get(f"{base_b}/mail/drafts")).json()["drafts"]
    assert draft_id not in [d["id"] for d in drafts_b]
    assert (await client.get(f"{base_b}/mail/drafts/{draft_id}")).status_code == 404
    assert (
        await client.post(f"{base_b}/mail/drafts/{draft_id}/mark-sent", headers=headers, json={})
    ).status_code == 404
    drafts_a = (await client.get(f"{base_a}/mail/drafts?contact_id={asa_a}")).json()["drafts"]
    assert [(d["id"], d["open_method"], d["status"]) for d in drafts_a] == [
        (draft_id, "gmail", "created")
    ]

    # The timeline: "Utkast öppnat i Gmail", not sent.
    emails = (await client.get(f"{base_a}/records/person/{asa_a}/emails?filter=all")).json()
    assert [(i["type"], i["open_method"], i["status"]) for i in emails["items"]] == [
        ("draft", "gmail", "not_sent_yet")
    ]

    # "Ja, markera som skickat": sent_at, Kontaktad and the follow-up timer.
    marked = await client.post(
        f"{base_a}/mail/drafts/{draft_id}/mark-sent", headers=headers, json={}
    )
    assert marked.status_code == 200, marked.text
    assert marked.json()["draft"]["status"] == "sent"
    assert marked.json()["draft"]["sent_at"] is not None
    async with in_context(owner_conn, org_id=org_a):
        cur = await owner_conn.execute(
            "select outreach_status from people where organization_id = %s and id = %s",
            (org_a, asa_a),
        )
        assert (await cur.fetchone()) == {"outreach_status": "contacted"}
        cur = await owner_conn.execute(
            "select source from outreach_events where organization_id = %s and contact_id = %s",
            (org_a, asa_a),
        )
        assert [r["source"] for r in await cur.fetchall()] == ["manual"]
        cur = await owner_conn.execute(
            "select kind, status, due_date from follow_ups where organization_id = %s"
            " and contact_id = %s",
            (org_a, asa_a),
        )
        timers = await cur.fetchall()
    assert [(t["kind"], t["status"]) for t in timers] == [("no_reply", "open")]
    async with in_context(owner_conn, org_id=org_b):
        cur = await owner_conn.execute(
            "select outreach_status from people where organization_id = %s and id = %s",
            (org_b, asa_b),
        )
        assert (await cur.fetchone()) == {"outreach_status": "not_contacted"}
        cur = await owner_conn.execute(
            "select count(*) as n from follow_ups where organization_id = %s", (org_b,)
        )
        assert (await cur.fetchone()) == {"n": 0}


async def test_changing_open_drafts_in_is_audited(
    client: httpx.AsyncClient, fake: FakeGoogle, user: dict[str, Any], owner_conn: AppConnection
) -> None:
    slug = f"gp-{uuid.uuid4().hex[:8]}"
    org = await create_org(owner_conn, "Val AB", slug)
    await add_member(owner_conn, org, user["id"])
    query = await _start(client, fake)
    fake.claims = {"email": user["email"], "sub": _sub()}
    await _callback(client, query["state"])
    headers = {"Origin": get_settings().app_base_url}

    for method in ("mailto", "mailto", "gmail"):
        saved = await client.put(
            f"/api/o/{slug}/mail/preferences",
            headers=headers,
            json={"default_open_method": method},
        )
        assert saved.status_code == 200, saved.text

    async with in_context(owner_conn, org_id=org):
        cur = await owner_conn.execute(
            "select metadata from audit_log where organization_id = %s"
            " and action = 'mail_preference.open_method_changed' order by occurred_at, id",
            (org,),
        )
        rows = [r["metadata"] for r in await cur.fetchall()]
    # The unchanged second save writes nothing.
    assert rows == [
        {"from_method": "gmail", "to_method": "mailto"},
        {"from_method": "mailto", "to_method": "gmail"},
    ]
