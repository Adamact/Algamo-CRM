#!/usr/bin/env python3
"""Check the security headers of a running CRM (#103).

    python3 scripts/check_headers.py https://crm.algamo.se

Called by deploy/deploy.sh after the health check, and by the `nginx-config` CI job
against a container (tests/nginx/). Standard library only. Exit 1 with one line per
problem. Expectations: deploy/nginx/snippets/crm-security-headers.conf, docs/ops/nginx.md.
"""

import http.client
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
}
# Present (value checked by prefix): the enforced baseline and the strict report-only CSP.
CSP_PREFIXES = {
    "content-security-policy": "default-src 'self'",
    "content-security-policy-report-only": "default-src 'self'; script-src 'self'",
}
# path -> extra expectations
PATHS = {
    "/": {"cache-control": "no-cache"},
    "/api/health": {},
}


def fetch(
    base_url: str, path: str, *, host: str | None = None, insecure: bool = False
) -> tuple[int, dict[str, str]]:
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
        conn.request("GET", path, headers={"Host": host or parts.netloc})
        response = conn.getresponse()
        response.read()
        return response.status, {k.lower(): v for k, v in response.getheaders()}
    finally:
        conn.close()


def header_problems(label: str, headers: dict[str, str], extra: dict[str, str]) -> list[str]:
    problems = []
    for name, value in {**EXPECTED, **extra}.items():
        if headers.get(name) != value:
            problems.append(f"{label}: {name} is {headers.get(name)!r}, expected {value!r}")
    for name, prefix in CSP_PREFIXES.items():
        if not headers.get(name, "").startswith(prefix):
            problems.append(f"{label}: {name} missing or not starting with {prefix!r}")
    server = headers.get("server", "")
    if any(ch.isdigit() for ch in server):
        problems.append(f"{label}: Server header reveals a version ({server!r})")
    return problems


def check(base_url: str, *, host: str | None = None, insecure: bool = False) -> list[str]:
    problems: list[str] = []
    for path, extra in PATHS.items():
        try:
            status, headers = fetch(base_url, path, host=host, insecure=insecure)
        except OSError as error:
            problems.append(f"GET {path}: {type(error).__name__}: {error}")
            continue
        if status >= 400:
            problems.append(f"GET {path}: status {status}")
        problems += header_problems(f"GET {path}", headers, extra)
    return problems


def main(argv: list[str]) -> int:
    if len(argv) != 2 or not argv[1].startswith("https://"):
        print("usage: check_headers.py https://<host>", file=sys.stderr)
        return 2
    problems = check(argv[1].rstrip("/"))
    for problem in problems:
        print(f"check_headers: {problem}", file=sys.stderr)
    if not problems:
        print(f"check_headers: {argv[1]} OK")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
