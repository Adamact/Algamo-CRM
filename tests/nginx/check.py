"""Assertions of the nginx config test (#103), run by tests/nginx/run.sh against the CRM
server block in an nginx 1.18 container (Ubuntu 22.04's version). Not collected by pytest
(no test_ prefix): it needs the container.

    python3 tests/nginx/check.py <log dir>
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

from check_headers import check, fetch, header_problems

HOST = "crm.example.test"
HTTPS = "https://127.0.0.1"


def get(path: str, scheme: str = "https") -> tuple[int, dict[str, str]]:
    base = HTTPS if scheme == "https" else "http://127.0.0.1"
    return fetch(base, path, host=HOST, insecure=True)


def main(log_dir: Path) -> int:
    problems = check(HTTPS, host=HOST, insecure=True)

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

    for path in ("/assets/app.js.map", "/.env", "/assets/.hidden"):
        status, _ = get(path)
        if status != 404:
            problems.append(f"{path}: status {status}, expected 404")

    status, headers = get("/companies", scheme="http")
    if status != 301 or headers.get("location") != f"https://{HOST}/companies":
        problems.append(f"http: {status} -> {headers.get('location')!r}, expected 301 to https")

    get("/api/auth/microsoft/callback?code=secret123&state=abc")
    log = "".join(p.read_text(encoding="utf-8") for p in log_dir.glob("*.access.log"))
    if "/api/auth/microsoft/callback" not in log:
        problems.append("access log: the OAuth callback request is missing")
    if "secret123" in log or "state=abc" in log:
        problems.append("access log: contains the query string")

    for problem in problems:
        print(f"nginx-config: {problem}", file=sys.stderr)
    print(f"nginx-config: {'FAILED' if problems else 'OK'} ({len(problems)} problem(s))")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1])))
