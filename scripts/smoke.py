#!/usr/bin/env python3
"""Smoke test of a deployed CRM instance with test login (#104): staging, or a local run.

    python3 scripts/smoke.py --base-url https://crm-staging.algamo.se \\
        --basic-auth-env STAGING_BASIC_AUTH

Called by deploy/deploy.sh for crm-staging after the health poll and the header check.
Standard library only. In order, stopping at the first failure:

1. `GET /api/health` answers 200 `ok` without credentials (exempt from basic auth).
2. With `--basic-auth-env`: without credentials, `GET /` and `POST /api/test/login` answer
   401, so nginx basic auth is in front of the app and its test login.
3. `GET /` (the SPA index) answers 200 HTML with the app's root element.
4. `POST /api/test/login` as a seeded user (`--email`, default the first seeded owner,
   docs/seeding.md) answers 204 and sets the session cookie.
5. `GET /api/me/organizations` lists an organization, and its Företag list
   (`GET /api/o/<slug>/companies`) answers 200.
6. `POST /api/auth/logout` ends the session again.

`--basic-auth-env NAME` names the environment variable holding `user:password`. Output is
one line per check; never a password, a cookie or a record's name. Exit 0 when every
check passed, 1 when one failed, 2 on a usage error.
"""

import argparse
import base64
import http.client
import json
import os
import ssl
import sys
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, urlsplit

# The first owner `crm db-seed` creates (docs/seeding.md); fictional, reserved domain.
DEFAULT_EMAIL = "asa.ohman@demo-programvara.example"
SESSION_COOKIE_SUFFIX = "crm_session"  # `__Host-crm_session` on staging, `crm_session` locally
TIMEOUT = 15


class SmokeFailure(Exception):
    """A check failed; the message names the check and the status, never a secret."""


@dataclass
class Response:
    status: int
    headers: dict[str, str]
    set_cookies: list[str] = field(default_factory=list)
    body: bytes = b""

    def json(self) -> Any:
        try:
            return json.loads(self.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None


@dataclass
class Client:
    base_url: str
    basic_auth: str | None = None
    cookie: str | None = None

    @property
    def origin(self) -> str:
        parts = urlsplit(self.base_url)
        return f"{parts.scheme}://{parts.netloc}"

    def request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        authenticate: bool = True,
    ) -> Response:
        parts = urlsplit(self.base_url)
        conn: http.client.HTTPConnection
        if parts.scheme == "https":
            conn = http.client.HTTPSConnection(
                parts.hostname or "",
                parts.port or 443,
                context=ssl.create_default_context(),
                timeout=TIMEOUT,
            )
        else:
            conn = http.client.HTTPConnection(
                parts.hostname or "", parts.port or 80, timeout=TIMEOUT
            )
        headers = {"Host": parts.netloc, "Accept": "application/json, text/html"}
        if authenticate and self.basic_auth is not None:
            token = base64.b64encode(self.basic_auth.encode("utf-8")).decode("ascii")
            headers["Authorization"] = f"Basic {token}"
        if self.cookie is not None:
            headers["Cookie"] = self.cookie
        payload = None
        if method != "GET":
            # What the frontend API client sends: the CSRF check needs our own Origin and
            # the custom header (src/crm/security/csrf.py).
            headers["Origin"] = self.origin
            headers["X-CRM-Request"] = "1"
            if body is not None:
                payload = json.dumps(body).encode("utf-8")
                headers["Content-Type"] = "application/json"
        try:
            conn.request(method, path, body=payload, headers=headers)
            raw = conn.getresponse()
            data = raw.read()
            pairs = raw.getheaders()
        except (OSError, http.client.HTTPException) as error:
            raise SmokeFailure(f"{method} {path}: {type(error).__name__}") from error
        finally:
            conn.close()
        return Response(
            status=raw.status,
            headers={name.lower(): value for name, value in pairs},
            set_cookies=[value for name, value in pairs if name.lower() == "set-cookie"],
            body=data,
        )


def session_cookie(set_cookies: list[str]) -> str | None:
    """`name=value` of the session cookie among the Set-Cookie headers, else None."""
    for header in set_cookies:
        pair = header.split(";", 1)[0].strip()
        name, _, value = pair.partition("=")
        if name.endswith(SESSION_COOKIE_SUFFIX) and value:
            return pair
    return None


def _expect(label: str, response: Response, status: int) -> None:
    if response.status != status:
        raise SmokeFailure(f"{label}: status {response.status}, expected {status}")


def check_health(client: Client) -> str:
    response = client.request("GET", "/api/health", authenticate=False)
    _expect("GET /api/health without credentials", response, 200)
    body = response.json()
    status = body.get("status") if isinstance(body, dict) else None
    if status != "ok":
        raise SmokeFailure(f"GET /api/health: status {status!r}, expected 'ok'")
    return "GET /api/health: 200 ok, no credentials needed"


def check_locked(client: Client) -> str:
    _expect(
        "GET / without credentials (basic auth missing?)",
        client.request("GET", "/", authenticate=False),
        401,
    )
    _expect(
        "POST /api/test/login without credentials (basic auth missing?)",
        client.request("POST", "/api/test/login", body={"email": ""}, authenticate=False),
        401,
    )
    return "basic auth: / and /api/test/login answer 401 without credentials"


def check_index(client: Client) -> str:
    response = client.request("GET", "/")
    _expect("GET /", response, 200)
    if not response.headers.get("content-type", "").startswith("text/html"):
        raise SmokeFailure("GET /: not HTML")
    if b'id="root"' not in response.body:
        raise SmokeFailure("GET /: the app shell has no root element")
    return "GET /: the app shell loads"


def check_login(client: Client, email: str) -> str:
    response = client.request("POST", "/api/test/login", body={"email": email})
    if response.status == 404:
        raise SmokeFailure("POST /api/test/login: 404, test login is not enabled")
    if response.status == 401:
        raise SmokeFailure("POST /api/test/login: 401, the user is not seeded (crm db-seed)")
    _expect("POST /api/test/login", response, 204)
    cookie = session_cookie(response.set_cookies)
    if cookie is None:
        raise SmokeFailure("POST /api/test/login: no session cookie")
    client.cookie = cookie
    return "test login: signed in as the seeded user"


def check_companies(client: Client) -> str:
    response = client.request("GET", "/api/me/organizations")
    _expect("GET /api/me/organizations", response, 200)
    body = response.json()
    organizations = body.get("organizations") if isinstance(body, dict) else None
    active = [
        org
        for org in organizations or []
        if isinstance(org, dict) and org.get("status") == "active"
    ]
    if not active:
        raise SmokeFailure("GET /api/me/organizations: the user has no active organization")
    slug = str(active[0].get("slug", ""))
    response = client.request("GET", f"/api/o/{quote(slug, safe='')}/companies?limit=1")
    _expect("GET /api/o/<slug>/companies", response, 200)
    body = response.json()
    if not isinstance(body, dict) or not isinstance(body.get("companies"), list):
        raise SmokeFailure("GET /api/o/<slug>/companies: no companies list in the response")
    return f"Företag list: 200, {body.get('total', '?')} companies"


def check_logout(client: Client) -> str:
    _expect("POST /api/auth/logout", client.request("POST", "/api/auth/logout"), 204)
    client.cookie = None
    return "signed out"


def run(client: Client, email: str, *, expect_basic_auth: bool) -> int:
    steps = [lambda: check_health(client)]
    if expect_basic_auth:
        steps.append(lambda: check_locked(client))
    steps += [
        lambda: check_index(client),
        lambda: check_login(client, email),
        lambda: check_companies(client),
        lambda: check_logout(client),
    ]
    for step in steps:
        try:
            print(f"smoke: OK   {step()}")
        except SmokeFailure as failure:
            print(f"smoke: FAIL {failure}", file=sys.stderr)
            return 1
    print(f"smoke: {client.base_url} passed")
    return 0


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="smoke.py", description="Smoke test a CRM instance that has test login enabled."
    )
    parser.add_argument("--base-url", required=True, help="e.g. https://crm-staging.algamo.se")
    parser.add_argument(
        "--basic-auth-env",
        metavar="NAME",
        help="environment variable holding user:password for nginx basic auth",
    )
    parser.add_argument("--email", default=DEFAULT_EMAIL, help="seeded user to sign in as")
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    try:
        args = parse_args(argv)
    except SystemExit as exit_:
        return int(exit_.code or 0)
    base_url = args.base_url.rstrip("/")
    if urlsplit(base_url).scheme not in ("http", "https") or not urlsplit(base_url).hostname:
        print("smoke: --base-url must be an http(s) URL", file=sys.stderr)
        return 2
    basic_auth = None
    if args.basic_auth_env:
        basic_auth = os.environ.get(args.basic_auth_env, "")
        user, _, password = basic_auth.partition(":")
        if not user or not password:
            print(f"smoke: {args.basic_auth_env} must hold user:password", file=sys.stderr)
            return 2
    client = Client(base_url=base_url, basic_auth=basic_auth)
    return run(client, args.email, expect_basic_auth=basic_auth is not None)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
