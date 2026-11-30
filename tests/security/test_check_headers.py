"""The post-deploy header check (scripts/check_headers.py) matches the nginx snippet."""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from check_headers import CSP_PREFIXES, EXPECTED, header_problems  # noqa: E402

SNIPPET = (ROOT / "deploy/nginx/snippets/crm-security-headers.conf").read_text(encoding="utf-8")


def _snippet_headers() -> dict[str, str]:
    found = {}
    for name, value in re.findall(r'^add_header ([\w-]+) "([^"]*)" always;', SNIPPET, re.M):
        found[name.lower()] = value
    return found


def test_the_checker_expects_exactly_what_nginx_sends() -> None:
    sent = _snippet_headers()
    for name, value in EXPECTED.items():
        assert sent[name] == value, name
    for name, prefix in CSP_PREFIXES.items():
        assert sent[name].startswith(prefix), name


def test_good_headers_pass_and_gaps_are_named() -> None:
    good = {**_snippet_headers(), "server": "nginx"}
    assert header_problems("GET /", good, {}) == []

    bad = {k: v for k, v in good.items() if k != "x-frame-options"}
    bad["server"] = "nginx/1.18.0"
    problems = header_problems("GET /", bad, {"cache-control": "no-cache"})
    assert any("x-frame-options" in p for p in problems)
    assert any("cache-control" in p for p in problems)
    assert any("reveals a version" in p for p in problems)
