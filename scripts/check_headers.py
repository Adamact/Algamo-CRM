#!/usr/bin/env python3
"""Check the security headers of a running CRM (#103).

    python3 scripts/check_headers.py https://crm.algamo.se
    python3 scripts/check_headers.py https://crm-staging.algamo.se \\
        --basic-auth-env STAGING_BASIC_AUTH

Called by deploy/deploy.sh after the health check, and by the `nginx-config` CI job
against a container (tests/nginx/). Standard library only. Exit 1 with one line per
problem. Expectations: deploy/nginx/snippets/crm-security-headers.conf, docs/ops/nginx.md.
Staging sits behind nginx basic auth (#104): `--basic-auth-env NAME` names the environment
variable holding `user:password`; the value is never printed.
"""

import base64
import http.client
import os
import re
import ssl
import sys
from urllib.parse import urlsplit

EXPECTED = {
    "strict-transport-security": "max-age=63072000; includeSubDomains",
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "strict-origin-when-cross-origin",
    "permissions-policy": "camera=(), microphone=(), geolocation=(), payment=()",
    "cross-origin-opener-policy": "same-origin",
    "cross-origin-resource-policy": "same-origin",
    "x-robots-tag": "noindex, nofollow",
    # The enforced baseline and the strict report-only CSP, compared in full: a policy that
    # only starts right could still have gained 'unsafe-inline' or lost a directive.
    # tests/unit/test_deploy_templates.py keeps these equal to the nginx snippet.
    "content-security-policy": (
        "default-src 'self'; frame-ancestors 'none'; base-uri 'self'; "
        "form-action 'self' https://login.microsoftonline.com"
    ),
    "content-security-policy-report-only": (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; "
        "font-src 'self'; connect-src 'self'; worker-src 'self'; frame-src 'self'; "
        "frame-ancestors 'none'; form-action 'self' https://login.microsoftonline.com; "
        "base-uri 'none'; object-src 'none'; upgrade-insecure-requests; "
        "report-uri /api/csp-report"
    ),
}
# path -> extra expectations
PATHS = {
    "/": {"cache-control": "no-cache"},
    "/api/health": {},
}
# A file under /assets/ is checked too: that location sets its own Cache-Control, and nginx
# drops every inherited add_header in a location that has one.
ASSET_EXPECTED = {"cache-control": "public, max-age=31536000, immutable"}
_ASSET_REF = re.compile(r"""(?:src|href)=["'](/assets/[^"'?#]+)""")


def basic_auth_header(credentials: str) -> str:
    """`Authorization` value for `user:password`."""
    return "Basic " + base64.b64encode(credentials.encode("utf-8")).decode("ascii")


def fetch(
    base_url: str,
    path: str,
    *,
    host: str | None = None,
    insecure: bool = False,
    basic_auth: str | None = None,
) -> tuple[int, dict[str, str]]:
    status, headers, _body = fetch_body(
        base_url, path, host=host, insecure=insecure, basic_auth=basic_auth
    )
    return status, headers


def fetch_body(
    base_url: str,
    path: str,
    *,
    host: str | None = None,
    insecure: bool = False,
    basic_auth: str | None = None,
) -> tuple[int, dict[str, str], str]:
    parts = urlsplit(base_url)
    context = ssl.create_default_context()
    if insecure:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    conn: http.client.HTTPConnection
    if parts.scheme == "https":
        conn = http.client.HTTPSConnection(
            parts.hostname or "", parts.port or 443, context=context, timeout=10
        )
    else:
        conn = http.client.HTTPConnection(parts.hostname or "", parts.port or 80, timeout=10)
    try:
        headers = {"Host": host or parts.netloc}
        if basic_auth is not None:
            headers["Authorization"] = basic_auth_header(basic_auth)
        conn.request("GET", path, headers=headers)
        response = conn.getresponse()
        body = response.read().decode("utf-8", errors="replace")
        return response.status, {k.lower(): v for k, v in response.getheaders()}, body
    finally:
        conn.close()


def header_problems(label: str, headers: dict[str, str], extra: dict[str, str]) -> list[str]:
    problems = []
    for name, value in {**EXPECTED, **extra}.items():
        if headers.get(name) != value:
            problems.append(f"{label}: {name} is {headers.get(name)!r}, expected {value!r}")
    server = headers.get("server", "")
    if any(ch.isdigit() for ch in server):
        problems.append(f"{label}: Server header reveals a version ({server!r})")
    return problems


def check(
    base_url: str,
    *,
    host: str | None = None,
    insecure: bool = False,
    basic_auth: str | None = None,
) -> list[str]:
    problems: list[str] = []
    shell = ""
    for path, extra in PATHS.items():
        try:
            status, headers, body = fetch_body(
                base_url, path, host=host, insecure=insecure, basic_auth=basic_auth
            )
        except OSError as error:
            problems.append(f"GET {path}: {type(error).__name__}: {error}")
            continue
        if status >= 400:
            problems.append(f"GET {path}: status {status}")
        problems += header_problems(f"GET {path}", headers, extra)
        if path == "/":
            shell = body
    asset = asset_path(shell)
    if asset is None:
        problems.append("GET /: the app shell references no /assets/ file to check")
        return problems
    try:
        status, headers = fetch(
            base_url, asset, host=host, insecure=insecure, basic_auth=basic_auth
        )
    except OSError as error:
        return [*problems, f"GET {asset}: {type(error).__name__}: {error}"]
    if status >= 400:
        problems.append(f"GET {asset}: status {status}")
    return problems + header_problems(f"GET {asset}", headers, ASSET_EXPECTED)


def asset_path(shell: str) -> str | None:
    """The first `/assets/...` file the app shell (index.html) loads."""
    match = _ASSET_REF.search(shell)
    return match.group(1) if match else None


def main(argv: list[str]) -> int:
    args = argv[1:]
    basic_auth = None
    if len(args) == 3 and args[1] == "--basic-auth-env":
        basic_auth = os.environ.get(args[2], "")
        if ":" not in basic_auth:
            print(f"check_headers: {args[2]} must hold user:password", file=sys.stderr)
            return 2
        args = args[:1]
    if len(args) != 1 or not args[0].startswith("https://"):
        print("usage: check_headers.py https://<host> [--basic-auth-env NAME]", file=sys.stderr)
        return 2
    problems = check(args[0].rstrip("/"), basic_auth=basic_auth)
    for problem in problems:
        print(f"check_headers: {problem}", file=sys.stderr)
    if not problems:
        print(f"check_headers: {args[0]} OK")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
