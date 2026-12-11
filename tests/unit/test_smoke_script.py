"""The staging smoke test (#104): scripts/smoke.py against a stub of nginx + the API."""

import base64
import json
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import ClassVar

import pytest

import smoke

CREDENTIALS = "smoke-runner:fiktivt-losenord"
EMAIL = smoke.DEFAULT_EMAIL
COOKIE = "__Host-crm_session"
TOKEN = "fiktiv-sessionstoken"  # noqa: S105 - the stub's fictional session token
SHELL = b'<!doctype html><html><body><div id="root"></div></body></html>'


@dataclass
class Behaviour:
    """What the stub answers; each test changes one thing."""

    basic_auth: bool = True
    health_status: int = 200
    health_body: str = "ok"
    test_login: bool = True
    seeded: bool = True
    organizations: list[dict] = field(
        default_factory=lambda: [
            {"slug": "demo-programvara", "status": "active", "name": "Demo Programvara AB"}
        ]
    )
    companies_status: int = 200
    seen: list[str] = field(default_factory=list)
    logged_out: bool = False


class Stub(BaseHTTPRequestHandler):
    behaviour: ClassVar[Behaviour]

    def log_message(self, format: str, *args: object) -> None:
        pass

    def _send(self, status: int, body: bytes = b"", ctype: str = "application/json",
              headers: dict[str, str] | None = None) -> None:  # fmt: skip
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, value: object) -> None:
        self._send(status, json.dumps(value).encode())

    def _authorized(self) -> bool:
        expected = "Basic " + base64.b64encode(CREDENTIALS.encode()).decode()
        return self.headers.get("Authorization") == expected

    def _handle(self) -> None:
        b = self.behaviour
        path = self.path.split("?", 1)[0]
        b.seen.append(f"{self.command} {path}")
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""

        # nginx: basic auth in front of everything but /api/health.
        if path == "/api/health":
            self._json(b.health_status, {"status": b.health_body})
            return
        if b.basic_auth and not self._authorized():
            self._send(401, b"401", "text/html", {"WWW-Authenticate": 'Basic realm="staging"'})
            return

        # The app: the CSRF check on unsafe methods.
        if self.command == "POST" and (
            self.headers.get("X-CRM-Request") != "1"
            or self.headers.get("Origin") != f"http://{self.headers.get('Host')}"
        ):
            self._json(403, {"error": {"code": "csrf_failed"}})
            return
        signed_in = self.headers.get("Cookie") == f"{COOKIE}={TOKEN}"

        if path == "/" and self.command == "GET":
            self._send(200, SHELL, "text/html; charset=utf-8")
        elif path == "/api/test/login" and self.command == "POST":
            if not b.test_login:
                self._json(404, {"error": {"code": "not_found"}})
            elif not b.seeded or json.loads(body).get("email") != EMAIL:
                self._json(401, {"error": {"code": "invalid_credentials"}})
            else:
                cookie = f"{COOKIE}={TOKEN}; HttpOnly; Path=/; SameSite=lax; Secure"
                self._send(204, headers={"Set-Cookie": cookie})
        elif not signed_in:
            self._json(401, {"error": {"code": "not_authenticated"}})
        elif path == "/api/me/organizations":
            self._json(200, {"organizations": b.organizations})
        elif path == "/api/o/demo-programvara/companies":
            if b.companies_status != 200:
                self._json(b.companies_status, {"error": {"code": "forbidden"}})
            else:
                self._json(200, {"companies": [{"id": "x"}], "total": 300})
        elif path == "/api/auth/logout" and self.command == "POST":
            b.logged_out = True
            self._send(204)
        else:
            self._json(404, {"error": {"code": "not_found"}})

    do_GET = do_POST = _handle


@pytest.fixture
def stub() -> Iterator[tuple[str, Behaviour]]:
    behaviour = Behaviour()
    handler = type("BoundStub", (Stub,), {"behaviour": behaviour})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", behaviour
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def auth_env(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    monkeypatch.setenv("STAGING_BASIC_AUTH", CREDENTIALS)
    return ["--basic-auth-env", "STAGING_BASIC_AUTH"]


def test_a_healthy_locked_down_staging_passes_and_signs_out_again(
    stub: tuple[str, Behaviour], auth_env: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    url, behaviour = stub
    assert smoke.main(["--base-url", url + "/", *auth_env]) == 0
    out = capsys.readouterr()
    assert "Företag list: 200, 300 companies" in out.out
    assert "basic auth: / and /api/test/login answer 401" in out.out
    assert behaviour.logged_out
    assert behaviour.seen[:3] == ["GET /api/health", "GET /", "POST /api/test/login"]
    # Never a password, the basic-auth value, the session token or a record's name.
    printed = out.out + out.err
    for secret in ("fiktivt-losenord", CREDENTIALS, TOKEN, "Demo Programvara AB"):
        assert secret not in printed


def test_without_basic_auth_the_lock_check_is_skipped(
    stub: tuple[str, Behaviour], capsys: pytest.CaptureFixture[str]
) -> None:
    url, behaviour = stub
    behaviour.basic_auth = False
    assert smoke.main(["--base-url", url]) == 0
    assert "basic auth" not in capsys.readouterr().out


def test_staging_without_basic_auth_in_front_fails(
    stub: tuple[str, Behaviour], auth_env: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    url, behaviour = stub
    behaviour.basic_auth = False  # nginx forgot auth_basic: test login is open
    assert smoke.main(["--base-url", url, *auth_env]) == 1
    assert "GET / without credentials (basic auth missing?): status 200" in capsys.readouterr().err


def test_wrong_credentials_fail_at_the_app_shell(
    stub: tuple[str, Behaviour], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    url, _ = stub
    monkeypatch.setenv("STAGING_BASIC_AUTH", "smoke-runner:fel")
    assert smoke.main(["--base-url", url, "--basic-auth-env", "STAGING_BASIC_AUTH"]) == 1
    err = capsys.readouterr().err
    assert "GET /: status 401" in err and "fel" not in err.replace("FAIL", "")


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"health_status": 503, "health_body": "error"}, "GET /api/health without credentials"),
        ({"health_body": "degraded"}, "GET /api/health: status 'degraded'"),
        ({"test_login": False}, "test login is not enabled"),
        ({"seeded": False}, "the user is not seeded"),
        ({"organizations": []}, "the user has no active organization"),
        ({"organizations": [{"slug": "x", "status": "inactive"}]}, "no active organization"),
        ({"companies_status": 403}, "GET /api/o/<slug>/companies: status 403"),
    ],
)
def test_each_failure_is_named_and_exits_1(
    stub: tuple[str, Behaviour],
    auth_env: list[str],
    capsys: pytest.CaptureFixture[str],
    change: dict,
    message: str,
) -> None:
    url, behaviour = stub
    for name, value in change.items():
        setattr(behaviour, name, value)
    assert smoke.main(["--base-url", url, *auth_env]) == 1
    assert message in capsys.readouterr().err


def test_an_unreachable_instance_fails_without_a_traceback(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert smoke.main(["--base-url", "http://127.0.0.1:9"]) == 1
    assert "GET /api/health:" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("argv", "env"),
    [
        ([], None),  # --base-url is required
        (["--base-url", "crm-staging.algamo.se"], None),  # no scheme
        (["--base-url", "ftp://crm.example.test"], None),
        (["--base-url", "https://crm.example.test", "--basic-auth-env", "UNSET_VAR"], None),
        (
            ["--base-url", "https://crm.example.test", "--basic-auth-env", "SMOKE_AUTH"],
            "utan-kolon",
        ),
        (
            ["--base-url", "https://crm.example.test", "--basic-auth-env", "SMOKE_AUTH"],
            "fiktiv-anvandare:",
        ),
        (["--base-url", "https://crm.example.test", "--unknown"], None),
    ],
)
def test_usage_errors_exit_2(
    argv: list[str],
    env: str | None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv("UNSET_VAR", raising=False)
    if env is not None:
        monkeypatch.setenv("SMOKE_AUTH", env)
    assert smoke.main(argv) == 2
    if env is not None:
        assert env not in capsys.readouterr().err.replace("SMOKE_AUTH", "")


def test_arguments_parse_with_defaults() -> None:
    args = smoke.parse_args(["--base-url", "https://crm-staging.algamo.se"])
    assert args.basic_auth_env is None and args.email == smoke.DEFAULT_EMAIL
    args = smoke.parse_args(
        ["--base-url", "https://x.example.test", "--basic-auth-env", "A", "--email", "b@c.test"]
    )
    assert (args.basic_auth_env, args.email) == ("A", "b@c.test")


def test_the_session_cookie_is_picked_from_set_cookie_headers() -> None:
    assert smoke.session_cookie([f"{COOKIE}=abc; Path=/; Secure"]) == f"{COOKIE}=abc"
    assert smoke.session_cookie(["crm_session=dev; Path=/"]) == "crm_session=dev"
    assert smoke.session_cookie(["other=1; Path=/", f"{COOKIE}=; Max-Age=0"]) is None
    assert smoke.session_cookie([]) is None


def test_the_default_user_is_the_first_seeded_owner() -> None:
    from crm.fictional import email_for
    from crm.seed.seeders.orgs_and_members import MEMBERS, USERS

    owner = next(m for m in MEMBERS if m.role == "owner" and m.ended_days_ago is None)
    user = next(u for u in USERS if u.key == owner.user)
    assert email_for(user.first, user.last, user.domain) == smoke.DEFAULT_EMAIL
