import json
from datetime import date
from pathlib import Path

import pytest

import check_audit
from check_audit import load_ignores, npm_findings, pip_findings, report_problems, unignored

TODAY = date(2026, 12, 1)

PIP = {
    "dependencies": [
        {"name": "safe", "version": "1.0", "vulns": []},
        {
            "name": "oldlib",
            "version": "0.9",
            "vulns": [
                {"id": "PYSEC-2026-1", "aliases": ["GHSA-aaaa-bbbb-cccc"], "fix_versions": ["1.0"]}
            ],
        },
    ]
}
NPM = {
    "vulnerabilities": {
        "lowlib": {
            "severity": "low",
            "via": [{"source": 1, "url": "https://github.com/advisories/GHSA-low"}],
        },
        "badlib": {
            "severity": "high",
            "via": [{"source": 2, "url": "https://github.com/advisories/GHSA-1111-2222-3333"}],
        },
        "transitive": {"severity": "critical", "via": ["badlib"]},
    }
}


def test_pip_findings_carry_ids_and_aliases() -> None:
    [finding] = pip_findings(PIP)
    assert finding.package == "oldlib"
    assert finding.ids == {"PYSEC-2026-1", "GHSA-aaaa-bbbb-cccc"}


def test_npm_only_high_and_critical_count() -> None:
    names = {f.package for f in npm_findings(NPM)}
    assert names == {"badlib", "transitive"}


def test_ignores_need_reason_and_a_future_expiry() -> None:
    text = """
[[ignore]]
id = "GHSA-aaaa-bbbb-cccc"
reason = "No fix yet; the affected parser is never used."
expires = 2027-01-31

[[ignore]]
id = "GHSA-old"
reason = "was fine"
expires = 2026-11-30

[[ignore]]
id = "GHSA-noreason"
reason = ""
expires = 2027-01-01

[[ignore]]
id = "GHSA-nodate"
reason = "x"
"""
    ids, problems = load_ignores(text, TODAY)
    assert "GHSA-aaaa-bbbb-cccc" in ids
    assert any("GHSA-old: expired on 2026-11-30" in p for p in problems)
    assert any("GHSA-noreason: needs a reason" in p for p in problems)
    assert any("GHSA-nodate: needs an expiry date" in p for p in problems)


def test_an_ignored_alias_covers_the_finding() -> None:
    assert unignored(pip_findings(PIP), {"GHSA-aaaa-bbbb-cccc"}) == []
    assert len(unignored(pip_findings(PIP), set())) == 1
    # A finding without any advisory id can never be ignored.
    assert len(unignored(npm_findings(NPM), {"GHSA-1111-2222-3333", "2"})) == 1


def test_every_advisory_of_a_finding_must_be_ignored() -> None:
    report = {
        "vulnerabilities": {
            "badlib": {
                "severity": "high",
                "via": [
                    {"source": 2, "url": "https://github.com/advisories/GHSA-1111-2222-3333"},
                    {"source": 3, "url": "https://github.com/advisories/GHSA-4444-5555-6666"},
                    "another-package",
                ],
            }
        }
    }
    findings = npm_findings(report)

    # Ignoring one advisory does not hide the other.
    assert len(unignored(findings, {"GHSA-1111-2222-3333"})) == 1
    assert len(unignored(findings, {"2"})) == 1
    # Each advisory by any one of its ids.
    assert unignored(findings, {"GHSA-1111-2222-3333", "3"}) == []


@pytest.mark.parametrize(
    ("kind", "report"),
    [
        ("npm", {"error": {"code": "ENOTFOUND", "summary": "registry unreachable"}}),
        ("npm", {"message": "request failed"}),
        ("npm", {"vulnerabilities": {}, "error": {"code": "EAUDITNOLOCK"}}),
        ("npm", {"vulnerabilities": []}),
        ("npm", []),
        ("npm", None),
        ("pip", {}),
        ("pip", {"dependencies": []}),
        ("pip", {"dependencies": "none"}),
        ("pip", "text"),
    ],
)
def test_a_report_that_is_not_an_audit_result_is_a_problem(kind: str, report: object) -> None:
    assert report_problems(kind, report)


def test_real_reports_are_accepted() -> None:
    assert report_problems("pip", PIP) == []
    assert report_problems("npm", NPM) == []
    assert report_problems("npm", {"vulnerabilities": {}}) == []


@pytest.fixture
def ignore_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "audit-ignore.toml"
    path.write_text("", encoding="utf-8")
    monkeypatch.setattr(check_audit, "IGNORE_FILE", path)
    return path


def test_main_exit_codes(
    tmp_path: Path, ignore_file: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clean = tmp_path / "clean.json"
    clean.write_text(json.dumps({"dependencies": [{"name": "x", "version": "1", "vulns": []}]}))
    dirty = tmp_path / "dirty.json"
    dirty.write_text(json.dumps(PIP))

    assert check_audit.main(["x", "pip", str(clean)], TODAY) == 0
    assert check_audit.main(["x", "pip", str(dirty)], TODAY) == 1
    assert "vulnerable: oldlib" in capsys.readouterr().err
    assert check_audit.main(["x", "pip", str(tmp_path / "missing.json")], TODAY) == 1

    npm_error = tmp_path / "npm-error.json"
    npm_error.write_text(json.dumps({"error": {"code": "ENOTFOUND", "summary": "offline"}}))
    assert check_audit.main(["x", "npm", str(npm_error)], TODAY) == 1
    assert "the audit did not run" in capsys.readouterr().err
    npm_clean = tmp_path / "npm-clean.json"
    npm_clean.write_text(json.dumps({"vulnerabilities": {}}))
    assert check_audit.main(["x", "npm", str(npm_clean)], TODAY) == 0

    ignore_file.write_text(
        '[[ignore]]\nid = "PYSEC-2026-1"\nreason = "fix in progress"\nexpires = 2027-01-01\n'
    )
    assert check_audit.main(["x", "pip", str(dirty)], TODAY) == 0
    ignore_file.write_text(
        '[[ignore]]\nid = "PYSEC-2026-1"\nreason = "fix in progress"\nexpires = 2026-01-01\n'
    )
    assert check_audit.main(["x", "pip", str(dirty)], TODAY) == 1


def test_the_repositorys_ignore_file_is_valid() -> None:
    _ids, problems = load_ignores(check_audit.IGNORE_FILE.read_text(encoding="utf-8"), TODAY)
    assert problems == []
