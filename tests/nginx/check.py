"""Assertions of the nginx config test (#103), run by tests/nginx/run.sh against the CRM
server block in an nginx 1.18 container (Ubuntu 22.04's version). Not collected by pytest
(no test_ prefix): it needs the container. The staging block (#104) is checked with the
throwaway basic-auth user in STAGING_BASIC_AUTH (user:password) and gate secret in
STAGING_GATE, set by run.sh.

    python3 tests/nginx/check.py <log dir>
"""

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

from check_headers import check, fetch, fetch_body, header_problems

HOST = "crm.example.test"
STAGING_HOST = "crm-staging.example.test"
# The ports Docker published for the container (run.sh), not the machine's 80 and 443.
HTTPS = os.environ.get("NGINX_HTTPS", "https://127.0.0.1")  # noqa: TID251
HTTP = os.environ.get("NGINX_HTTP", "http://127.0.0.1")  # noqa: TID251
# Everything on staging but /api/health asks for credentials: the app shell, client
# routes, assets, the API (test login and the OAuth callback included) and robots.txt.
STAGING_LOCKED = (
    "/",
    "/index.html",
    "/o/exempel/companies",
    "/assets/app.js",
    "/robots.txt",
    "/api/auth/session",
    "/api/test/login",
    "/api/auth/microsoft/callback?code=secret456&state=def",
    "/api/webhooks/graph/mail",
    # The Claude connector's consent page and its API (#391).
    "/connect/claude?request=abc",
    "/api/claude-connector/consent",
)
# The Claude connector's endpoints that Claude calls from Anthropic's cloud (#391): proxied
# to the app (ahead of the dot-file rule for the metadata) and, on staging, open.
MCP_OPEN = (
    "/.well-known/oauth-protected-resource/api/mcp",
    "/.well-known/oauth-protected-resource",
    "/.well-known/oauth-authorization-server/api/mcp/oauth",
    "/.well-known/oauth-authorization-server",
    "/api/mcp",
    "/api/mcp/oauth/register",
)


def get(path: str, scheme: str = "https") -> tuple[int, dict[str, str]]:
    base = HTTPS if scheme == "https" else HTTP
    return fetch(base, path, host=HOST, insecure=True)


def gate_seen(path: str, host: str, basic_auth: str | None = None) -> object:
    """The X-CRM-Staging-Gate value the stub upstream received for this request."""
    status, _, body = fetch_body(HTTPS, path, host=host, insecure=True, basic_auth=basic_auth)
    return json.loads(body).get("gate") if status == 200 else f"status {status}"


def staging_problems(basic_auth: str, gate: str) -> list[str]:
    def sget(path: str, auth: str | None = None) -> tuple[int, dict[str, str]]:
        return fetch(HTTPS, path, host=STAGING_HOST, insecure=True, basic_auth=auth)

    problems = []
    for path in STAGING_LOCKED:
        status, headers = sget(path)
        label = f"staging {path.split('?', 1)[0]} without credentials"
        if status != 401 or not headers.get("www-authenticate", "").startswith("Basic "):
            problems.append(f"{label}: {status}, expected 401 with a Basic challenge")
        # The 401 carries the same security headers (add_header ... always).
        problems += header_problems(label, headers, {})

    # Behind basic auth the app gets the gate secret that staging's test login requires
    # (security review 2026-12-12); production never sends one.
    if gate_seen("/api/auth/session", STAGING_HOST, basic_auth) != gate:
        problems.append("staging API: the X-CRM-Staging-Gate header did not reach the app")
    if gate_seen("/api/auth/session", HOST) is not None:
        problems.append("production API: an X-CRM-Staging-Gate header reached the app")

    status, _ = sget("/", basic_auth.split(":", 1)[0] + ":wrong-password")
    if status != 401:
        problems.append(f"staging / with a wrong password: {status}, expected 401")

    # /api/health is open without credentials, with the headers (X-Robots-Tag included).
    status, headers = sget("/api/health")
    if status != 200:
        problems.append(f"staging /api/health without credentials: {status}, expected 200")
    problems += header_problems("staging /api/health", headers, {})
    for path in MCP_OPEN:
        status, _ = sget(path)
        if status != 200:
            problems.append(f"staging {path} without credentials: {status}, expected the app")

    # With credentials: the same headers, caching and asset checks as production.
    problems += [
        f"staging: {p}"
        for p in check(HTTPS, host=STAGING_HOST, insecure=True, basic_auth=basic_auth)
    ]
    status, headers = sget("/o/exempel/companies", basic_auth)
    if status != 200 or headers.get("cache-control") != "no-cache":
        problems.append(
            f"staging SPA route: {status}, cache-control {headers.get('cache-control')!r}"
        )
    return problems


def main(log_dir: Path) -> int:
    problems = check(HTTPS, host=HOST, insecure=True)

    # Production has no basic auth at all (#104: the staging lines are removed).
    status, headers = get("/")
    if status != 200 or "www-authenticate" in headers:
        problems.append(f"production /: {status}, expected 200 without a Basic challenge")

    status, headers = get("/o/exempel/companies")
    if status != 200 or headers.get("cache-control") != "no-cache":
        problems.append(f"SPA route: {status}, cache-control {headers.get('cache-control')!r}")
    problems += header_problems("SPA route", headers, {})

    # The installable app (#133): worker and manifest always revalidated, never index.html.
    for path, content_type in (
        ("/sw.js", "application/javascript"),
        ("/manifest.webmanifest", "application/manifest+json"),
    ):
        status, headers = get(path)
        if status != 200 or headers.get("cache-control") != "no-cache":
            problems.append(f"{path}: {status}, cache-control {headers.get('cache-control')!r}")
        if not headers.get("content-type", "").startswith(content_type):
            problems.append(f"{path}: content-type {headers.get('content-type')!r}")
        problems += header_problems(path, headers, {})

    status, headers = get("/assets/app.js")
    if status != 200:
        problems.append(f"asset: status {status}")
    problems += header_problems(
        "asset", headers, {"cache-control": "public, max-age=31536000, immutable"}
    )

    for path in ("/assets/app.js.map", "/.env", "/assets/.hidden", "/.well-known/oauth"):
        status, _ = get(path)
        if status != 404:
            problems.append(f"{path}: status {status}, expected 404")
    for path in MCP_OPEN:
        status, headers = get(path)
        if status != 200:
            problems.append(f"{path}: status {status}, expected the app")
        problems += header_problems(path, headers, {})

    status, headers = get("/companies", scheme="http")
    if status != 301 or headers.get("location") != f"https://{HOST}/companies":
        problems.append(f"http: {status} -> {headers.get('location')!r}, expected 301 to https")

    # A throwaway user that run.sh generated for this container, not a setting.
    problems += staging_problems(
        os.environ["STAGING_BASIC_AUTH"],  # noqa: TID251
        os.environ["STAGING_GATE"],  # noqa: TID251
    )

    get("/api/auth/microsoft/callback?code=secret123&state=abc")
    log = "".join(p.read_text(encoding="utf-8") for p in log_dir.glob("*.access.log"))
    if "/api/auth/microsoft/callback" not in log:
        problems.append("access log: the OAuth callback request is missing")
    if any(leak in log for leak in ("secret123", "state=abc", "secret456", "state=def")):
        problems.append("access log: contains the query string")

    # Tokens in the path: invitations and admin-made password reset links. The API routes
    # are logged with the token as "-"; the frontend routes are served by index.html, so
    # nginx logs them as /index.html (the map covers them too, should that change).
    token = "pathtoken789"  # noqa: S105 - a made-up probe value
    for path, logged in (
        (f"/invite/{token}", None),
        (f"/reset-password/{token}", None),
        (f"/api/invitations/{token}/register", "/api/invitations/-/register"),
        (f"/api/auth/password-reset/{token}", "/api/auth/password-reset/-"),
    ):
        get(path)
        log = "".join(p.read_text(encoding="utf-8") for p in log_dir.glob("*.access.log"))
        if logged is not None and f" {logged} " not in log:
            problems.append(f"access log: {logged} is missing")
    if token in log:
        problems.append("access log: contains an invitation or reset token")

    for problem in problems:
        print(f"nginx-config: {problem}", file=sys.stderr)
    print(f"nginx-config: {'FAILED' if problems else 'OK'} ({len(problems)} problem(s))")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1])))
