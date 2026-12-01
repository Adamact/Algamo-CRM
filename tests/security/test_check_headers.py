"""The post-deploy header check (scripts/check_headers.py) matches the nginx snippet."""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from check_headers import ASSET_EXPECTED, EXPECTED, asset_path, header_problems  # noqa: E402

SNIPPET = (ROOT / "deploy/nginx/snippets/crm-security-headers.conf").read_text(encoding="utf-8")


def _snippet_headers() -> dict[str, str]:
    found = {}
    for name, value in re.findall(r'^add_header ([\w-]+) "([^"]*)" always;', SNIPPET, re.M):
        found[name.lower()] = value
    return found


def test_the_checker_expects_exactly_what_nginx_sends() -> None:
    # Whole values, both CSP headers included (#193): nothing is compared by prefix.
    assert _snippet_headers() == EXPECTED


def test_good_headers_pass_and_gaps_are_named() -> None:
    good = {**_snippet_headers(), "server": "nginx"}
    assert header_problems("GET /", good, {}) == []

    bad = {k: v for k, v in good.items() if k != "x-frame-options"}
    bad["server"] = "nginx/1.18.0"
    problems = header_problems("GET /", bad, {"cache-control": "no-cache"})
    assert any("x-frame-options" in p for p in problems)
    assert any("cache-control" in p for p in problems)
    assert any("reveals a version" in p for p in problems)


def test_a_csp_that_only_starts_right_is_a_problem() -> None:
    good = {**_snippet_headers(), "server": "nginx"}
    for name, old, new in (
        (
            "content-security-policy-report-only",
            "style-src 'self'",
            "style-src 'self' 'unsafe-inline'",
        ),
        ("content-security-policy-report-only", "; object-src 'none'", ""),
        ("content-security-policy", "frame-ancestors 'none'", "frame-ancestors *"),
    ):
        assert old in good[name]
        [problem] = header_problems("GET /", {**good, name: good[name].replace(old, new)}, {})
        assert problem.startswith(f"GET /: {name} is ")


def test_an_asset_must_carry_the_headers_and_the_immutable_cache_policy() -> None:
    good = {**_snippet_headers(), "server": "nginx", **ASSET_EXPECTED}
    assert header_problems("GET /assets/app.js", good, ASSET_EXPECTED) == []

    # A location with its own add_header that forgot to include the snippet.
    bare = {"server": "nginx", **ASSET_EXPECTED}
    assert len(header_problems("GET /assets/app.js", bare, ASSET_EXPECTED)) == len(EXPECTED)


def test_the_asset_to_check_comes_from_the_app_shell() -> None:
    shell = '<script type="module" crossorigin src="/assets/index-B1x2.js"></script>'
    assert asset_path(shell) == "/assets/index-B1x2.js"
    assert asset_path('<link rel="stylesheet" href="/assets/a.css">') == "/assets/a.css"
    assert asset_path("<html><body></body></html>") is None
