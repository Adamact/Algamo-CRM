"""Every guardrail rule with a passing and a failing sample (scripts/guardrails/samples/)."""

import re
from pathlib import Path

import pytest

from guardrails import allowlist, run
from guardrails.core import Finding, Repo, mask_digits, mask_email
from guardrails.r2_data import is_valid_personnummer, luhn_valid

ROOT = Path(__file__).resolve().parents[2]
SAMPLES = ROOT / "scripts" / "guardrails" / "samples"


def sample(name: str) -> str:
    return (SAMPLES / name).read_text(encoding="utf-8")


def scan(files: dict[str, str | None]) -> list[Finding]:
    return run(Repo.from_mapping(files))


def rules(findings: list[Finding]) -> set[str]:
    return {f.rule for f in findings}


def test_repository_passes_its_own_guardrails() -> None:
    findings = run(Repo.from_git(ROOT))
    assert findings == [], "\n".join(f.render() for f in findings)


# ---------------------------------------------------------------- R1


@pytest.mark.parametrize("path", ["src/crm/mail/graph.py", "frontend/src/lib/mail.ts"])
def test_r1_send_scopes_and_endpoints_fail(path: str) -> None:
    findings = scan({path: sample("r1_send.fail.sample")})
    assert rules(findings) <= {"r1-scope-name", "r1-send-endpoint"} and findings
    assert sorted(f.line for f in findings) == [1, 2, 3, 4, 5, 6]


@pytest.mark.parametrize("path", ["src/crm/mail/scopes.py", "frontend/src/lib/mail.ts"])
def test_r1_every_send_capable_scope_name_fails(path: str) -> None:
    findings = scan({path: sample("r1_scope_names.fail.sample")})
    assert [(f.rule, f.line) for f in findings] == [("r1-scope-name", n) for n in range(1, 8)]
    assert all("docs/email/never-send.md" in f.render() for f in findings)


def test_r1_gmail_send_calls_fail_even_in_the_google_package() -> None:
    findings = scan({"src/crm/mail/google/client.py": sample("r1_gmail_send.fail.sample")})
    assert rules(findings) == {"r1-send-endpoint"}
    assert sorted({f.line for f in findings}) == [1, 2, 3, 4]


def test_r1_gmail_send_calls_outside_the_google_package_also_name_the_api() -> None:
    findings = scan({"src/crm/mail/gmail.py": sample("r1_gmail_send.fail.sample")})
    assert rules(findings) == {"r1-send-endpoint", "r1-gmail-api"}
    assert sorted(f.line for f in findings if f.rule == "r1-gmail-api") == [3, 4]


@pytest.mark.parametrize(
    "path",
    ["src/crm/mail/sync/gmail.py", "src/crm/auth/google.py", "src/crm/mail/googlefoo/x.py"],
)
def test_r1_gmail_api_outside_the_google_package_fails(path: str) -> None:
    findings = scan({path: sample("r1_gmail_api.fail.sample")})
    # Its own host (lines 1-2) and the shared www.googleapis.com host (lines 3-5).
    assert [(f.rule, f.line) for f in findings] == [("r1-gmail-api", n) for n in range(1, 6)]
    assert all("docs/email/never-send.md" in f.render() for f in findings)


@pytest.mark.parametrize(
    "path", ["src/crm/mail/google/metadata.py", "tests/unit/test_gmail.py", "scripts/x.py"]
)
def test_r1_gmail_api_is_allowed_in_the_google_package_and_outside_src(path: str) -> None:
    assert scan({path: sample("r1_gmail_api.fail.sample")}) == []


@pytest.mark.parametrize(
    "path", ["src/crm/auth/google.py", "src/crm/mail/google/scopes.py", "frontend/src/lib/g.ts"]
)
def test_r1_send_capable_google_scopes_in_a_requested_scope_list_fail(path: str) -> None:
    findings = scan({path: sample("r1_google_scope_lists.fail.sample")})
    assert [(f.rule, f.line) for f in findings] == [("r1-scope-name", n) for n in (1, 2, 3, 4)]


@pytest.mark.parametrize("path", ["src/crm/mail/google/scopes.py", "src/crm/auth/google.py"])
def test_r1_google_sign_in_and_metadata_scopes_and_the_compose_window_pass(path: str) -> None:
    # Scope names on www.googleapis.com/auth/ are not Gmail API calls, outside the package too.
    assert scan({path: sample("r1_google_scope_lists.pass.sample")}) == []
    sign_in = 'JWKS = "https://www.googleapis.com/oauth2/v3/certs"\n'
    assert scan({path: sign_in}) == []


def test_r1_mail_send_is_still_refused_next_to_the_google_rules() -> None:
    findings = scan({"src/crm/auth/google.py": sample("r1_send.fail.sample")})
    assert ("r1-scope-name", 1) in [(f.rule, f.line) for f in findings]


def test_r1_gmail_links_and_sent_words_pass() -> None:
    assert scan({"src/crm/mail/links.py": sample("r1_links.pass.sample")}) == []


def test_r1_i18n_catalogs_may_name_scopes_but_nothing_else() -> None:
    text = sample("r1_i18n.sample")
    assert scan({"frontend/src/i18n/locales/sv.json": text}) == []
    assert rules(scan({"src/crm/mail/copy.py": text})) == {"r1-scope-name"}
    smtp = sample("r1_smtp.fail.sample")
    assert rules(scan({"frontend/src/i18n/locales/sv.json": smtp})) == {"r1-smtp"}


@pytest.mark.parametrize("path", [".env.example", "deploy/systemd/x.service.tmpl", "src/crm/x.py"])
def test_r1_smtp_urls_and_ssl_fail(path: str) -> None:
    findings = scan({path: sample("r1_smtp.fail.sample")})
    assert [(f.rule, f.line) for f in findings] == [("r1-smtp", 1), ("r1-smtp", 2)]


@pytest.mark.parametrize("path", ["src/crm/mail/imap/client.py", "scripts/x.py", "tests/x.py"])
def test_r1_smtp_clients_fail_but_imap_and_the_word_smtp_pass(path: str) -> None:
    # #126: IMAP is the only mail protocol; an SMTP client by its class is a finding too.
    findings = scan({path: sample("r1_smtp_client.fail.sample")})
    assert [(f.rule, f.line) for f in findings] == [("r1-smtp", n) for n in (1, 2, 3, 4)]
    assert scan({path: sample("r1_smtp_client.pass.sample")}) == []


def test_r1_draft_scopes_pass() -> None:
    assert scan({"src/crm/mail/graph.py": sample("r1_send.pass.sample")}) == []


def test_r1_allowed_in_forbidden_scopes_module_and_docs() -> None:
    text = sample("r1_send.fail.sample")
    files = {"src/crm/security/forbidden_scopes.py": text, "docs/README.md": text}
    assert scan(files) == []


def test_r1_mail_imports_fail() -> None:
    findings = scan({"src/crm/notify.py": sample("r1_imports.fail.sample")})
    assert rules(findings) == {"r1-smtp"}
    assert sorted(f.line for f in findings) == [1, 2, 5]


def test_r1_harmless_imports_pass() -> None:
    assert scan({"src/crm/notify.py": sample("r1_imports.pass.sample")}) == []


def test_r1_mail_modules_in_an_import_list_or_loaded_by_name_fail() -> None:
    findings = scan({"src/crm/notify.py": sample("r1_imports_listed.fail.sample")})
    assert [(f.rule, f.line) for f in findings] == [("r1-smtp", n) for n in (1, 2, 5, 6)]
    assert scan({"src/crm/notify.py": sample("r1_imports_listed.pass.sample")}) == []


def test_r1_graph_reply_and_forward_fail_but_their_draft_variants_pass() -> None:
    findings = scan({"src/crm/mail/graph.py": sample("r1_reply_forward.fail.sample")})
    assert [(f.rule, f.line) for f in findings] == [("r1-send-endpoint", n) for n in (1, 2, 3)]
    assert scan({"src/crm/mail/graph.py": sample("r1_reply_forward.pass.sample")}) == []


def test_r1_npm_mail_package_fails() -> None:
    findings = scan({"frontend/package.json": sample("package.fail.json.sample")})
    assert [(f.rule, f.line) for f in findings] == [("r1-send-dependency", 5)]


def test_r1_npm_without_mail_package_passes() -> None:
    assert scan({"frontend/package.json": sample("package.pass.json.sample")}) == []


def test_r1_python_mail_dependency_fails() -> None:
    findings = scan({"pyproject.toml": sample("pyproject.fail.toml.sample")})
    assert rules(findings) == {"r1-send-dependency"}


def test_this_repos_pyproject_passes() -> None:
    assert scan({"pyproject.toml": (ROOT / "pyproject.toml").read_text(encoding="utf-8")}) == []


# ---------------------------------------------------------------- R2


def test_r2_real_email_fails_and_is_masked() -> None:
    findings = scan({"tests/fixtures/contacts.py": sample("r2_email.fail.sample")})
    assert rules(findings) == {"r2-email"}
    rendered = findings[0].render()
    assert "k***@f***.se" in rendered
    assert "kalle@" not in rendered
    assert "foretaget" not in rendered


def test_r2_reserved_email_domains_pass() -> None:
    assert scan({"tests/fixtures/contacts.py": sample("r2_email.pass.sample")}) == []


def test_r2_email_rule_covers_docs() -> None:
    assert rules(scan({"docs/README.md": sample("r2_email.fail.sample")})) == {"r2-email"}


def test_r2_valid_personnummer_in_doc_fails_and_is_masked() -> None:
    findings = scan({"docs/README.md": sample("r2_personnummer.fail.sample")})
    assert rules(findings) == {"r2-personnummer"}
    assert "1212-1212" not in findings[0].render()


def test_r2_broken_check_digit_passes() -> None:
    assert scan({"docs/README.md": sample("r2_personnummer.pass.sample")}) == []


@pytest.mark.parametrize(
    ("yymmdd", "last4", "valid"),
    [
        ("121212", "1212", True),
        ("121212", "1213", False),
        ("121272", "1219", True),  # samordningsnummer (day + 60)
        ("121332", "1212", False),  # month 13
    ],
)
def test_personnummer_validation(yymmdd: str, last4: str, valid: bool) -> None:
    assert luhn_valid("12" * 5)
    assert is_valid_personnummer(yymmdd, last4) is valid


def test_r2_real_phone_in_tests_fails_and_is_masked() -> None:
    findings = scan({"tests/unit/test_contacts.py": sample("r2_phone.fail.sample")})
    assert rules(findings) == {"r2-phone"}
    assert "45 67" not in findings[0].render()


def test_r2_fiction_phone_ranges_pass() -> None:
    assert scan({"src/crm/fictional/people.py": sample("r2_phone.pass.sample")}) == []


def test_r2_phone_rule_only_applies_to_fixtures_and_seeds() -> None:
    assert scan({"src/crm/api/companies.py": sample("r2_phone.fail.sample")}) == []
    assert rules(scan({"src/crm/seed.py": sample("r2_phone.fail.sample")})) == {"r2-phone"}


@pytest.mark.parametrize(
    ("path", "fails"),
    [
        ("private/kunder.xlsx", True),
        ("exports/contacts.csv", True),
        ("inbox/offert.eml", True),
        ("exports/kunder.xlsm", True),
        ("exports/kunder.ods", True),
        ("exports/kunder.tsv", True),
        ("exports/kunder.ZIP", True),
        ("backup/crm.sqlite", True),
        ("backup/crm.sql.gz", True),
        ("frontend/public/logo.svg.gz", False),
        ("tests/fixtures/contacts.csv", False),
        ("docs/import/examples/companies.csv", False),
    ],
)
def test_r2_tracked_data_files(path: str, fails: bool) -> None:
    findings = scan({path: None})
    assert (rules(findings) == {"r2-data-file"}) is fails


# ---------------------------------------------------------------- license


def test_agpl_header_fails() -> None:
    findings = scan({"src/crm/core/helper.py": sample("license.fail.sample")})
    assert rules(findings) == {"license-agpl"}


# ---------------------------------------------------------------- docs


def test_unindexed_doc_fails() -> None:
    files = {"docs/README.md": "- [A](a.md)\n", "docs/a.md": "# A\n", "docs/x.md": "# X\n"}
    findings = scan(files)
    assert [(f.rule, f.path) for f in findings] == [("docs-index", "docs/x.md")]


def test_broken_relative_link_fails() -> None:
    files = {
        "docs/README.md": "- [A](a.md)\n",
        "docs/a.md": "See [b](b.md#top), [root](../README.md) and [web](https://example.com).\n",
        "README.md": "[docs](docs/README.md), [issues](../../issues), `[x](nope.md)`\n",
    }
    findings = scan(files)
    assert [(f.rule, f.path, f.value) for f in findings] == [
        ("docs-links", "docs/a.md", "b.md#top")
    ]


def test_links_in_code_blocks_are_ignored() -> None:
    files = {"docs/README.md": "```\n[x](missing.md)\n```\n"}
    assert scan(files) == []


# ---------------------------------------------------------------- allowlist


def test_allowlist_entry_without_reason_fails() -> None:
    entries, problems = allowlist.parse(sample("allowlist.fail.toml.sample"))
    assert entries == []
    assert [p.rule for p in problems] == ["allowlist"]
    assert "reason" in problems[0].message


def test_allowlist_entry_with_reason_suppresses_finding() -> None:
    files = {
        "guardrails.allowlist": sample("allowlist.pass.toml.sample"),
        "tests/unit/test_contact.py": sample("r2_email.fail.sample"),
    }
    assert scan(files) == []


def test_invalid_allowlist_entry_is_not_applied() -> None:
    files = {
        "guardrails.allowlist": sample("allowlist.fail.toml.sample"),
        "docs/README.md": sample("r2_email.fail.sample"),
    }
    assert rules(scan(files)) == {"allowlist", "r2-email"}


# ---------------------------------------------------------------- masking


def test_masking() -> None:
    # Values come from the samples so this file holds no real-looking data itself.
    email = re.search(r"\w+@\w+\.se", sample("r2_email.fail.sample"))
    phone = re.search(r"070[-\d ]+\d", sample("r2_phone.fail.sample"))
    assert email and phone
    assert mask_email(email.group(0)) == "k***@f***.se"
    assert mask_digits(phone.group(0)) == "07*-*** ** **"
