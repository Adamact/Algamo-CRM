"""Decide the dependency audit (#102) from pip-audit's and npm audit's JSON reports.

    uv run python scripts/check_audit.py pip pip-audit.json
    uv run python scripts/check_audit.py npm npm-audit.json

Fails on any Python vulnerability and on npm findings of severity high or critical, unless
every advisory of the finding is in `.github/audit-ignore.toml` (by any one of its ids)
with a reason and an expiry date. An npm finding can carry several advisories; ignoring one
of them never hides the others. Expired or reasonless ignore entries fail too, so an ignore
is never forgotten. A report that is not an audit result (npm's error report when the
registry is unreachable, an empty file) fails as well: no result is not "0 findings".

    [[ignore]]
    id = "GHSA-xxxx-xxxx-xxxx"     # or PYSEC-…, CVE-…
    reason = "No fix released; we never call the affected function."
    expires = 2027-01-31
"""

import json
import re
import sys
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
IGNORE_FILE = ROOT / ".github" / "audit-ignore.toml"
NPM_FAILING = {"high", "critical"}
_GHSA = re.compile(r"GHSA-[\w-]+")


@dataclass(frozen=True)
class Finding:
    package: str
    detail: str
    # One entry per advisory: the ids that name it (an id and its aliases).
    advisories: tuple[frozenset[str], ...]

    @property
    def ids(self) -> frozenset[str]:
        return frozenset().union(*self.advisories)

    def ignored_by(self, ignored: set[str]) -> bool:
        """Every advisory is ignored; a finding without an advisory id never is."""
        return bool(self.advisories) and all(ids & ignored for ids in self.advisories)

    def __str__(self) -> str:
        return f"{self.package}: {self.detail} ({', '.join(sorted(self.ids)) or 'no id'})"


def load_ignores(text: str, today: date) -> tuple[set[str], list[str]]:
    """Ignored ids that are still valid, and problems with the file itself."""
    problems: list[str] = []
    ids: set[str] = set()
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        return set(), [f"audit-ignore.toml: {error}"]
    for index, entry in enumerate(data.get("ignore", [])):
        label = f"audit-ignore.toml entry {index + 1}"
        if not isinstance(entry, dict) or not str(entry.get("id", "")).strip():
            problems.append(f"{label}: needs an id")
            continue
        label = f"audit-ignore.toml {entry['id']}"
        if not str(entry.get("reason", "")).strip():
            problems.append(f"{label}: needs a reason")
        expires = entry.get("expires")
        if not isinstance(expires, date):
            problems.append(f"{label}: needs an expiry date (expires = YYYY-MM-DD)")
        elif expires < today:
            problems.append(f"{label}: expired on {expires}; fix it or renew the entry")
        else:
            ids.add(str(entry["id"]))
    return ids, problems


def pip_findings(report: dict[str, Any]) -> list[Finding]:
    found = []
    for dependency in report.get("dependencies", []):
        for vuln in dependency.get("vulns", []):
            ids = frozenset([vuln.get("id", ""), *vuln.get("aliases", [])]) - {""}
            fixes = ", ".join(vuln.get("fix_versions", [])) or "no fix yet"
            found.append(
                Finding(
                    dependency.get("name", "?"),
                    f"{dependency.get('version')} (fix: {fixes})",
                    (ids,) if ids else (),
                )
            )
    return found


def npm_findings(report: dict[str, Any]) -> list[Finding]:
    found = []
    for name, vuln in (report.get("vulnerabilities") or {}).items():
        if vuln.get("severity") not in NPM_FAILING:
            continue
        advisories: list[frozenset[str]] = []
        for via in vuln.get("via", []):
            if not isinstance(via, dict):
                continue
            ids = set(_GHSA.findall(str(via.get("url", ""))))
            if via.get("source") is not None:
                ids.add(str(via["source"]))
            if ids:
                advisories.append(frozenset(ids))
        found.append(Finding(name, f"severity {vuln['severity']}", tuple(advisories)))
    return found


def unignored(findings: Iterable[Finding], ignored: set[str]) -> list[Finding]:
    return [f for f in findings if not f.ignored_by(ignored)]


def report_problems(kind: str, report: Any) -> list[str]:
    """Why `report` is not a result of the audit (so it must not count as "no findings")."""
    if not isinstance(report, dict):
        return [f"{kind} audit report is not a JSON object: the audit did not run"]
    if kind == "pip":
        if not isinstance(report.get("dependencies"), list) or not report["dependencies"]:
            return ["pip audit report lists no dependencies: the audit did not run"]
        return []
    if "error" in report or not isinstance(report.get("vulnerabilities"), dict):
        error = report.get("error")
        code = error.get("code") if isinstance(error, dict) else None
        return [
            "npm audit report has no `vulnerabilities`"
            + (f" (npm error {code})" if code else "")
            + ": the audit did not run"
        ]
    return []


def main(argv: list[str], today: date | None = None) -> int:
    if len(argv) != 3 or argv[1] not in ("pip", "npm"):
        print("usage: check_audit.py pip|npm <report.json>", file=sys.stderr)
        return 2
    kind, path = argv[1], Path(argv[2])
    text = IGNORE_FILE.read_text(encoding="utf-8") if IGNORE_FILE.exists() else ""
    ignored, problems = load_ignores(text, today or date.today())
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        problems.append(f"{kind} audit report unreadable ({error}): the audit did not run")
        report = None
    if report is not None:
        invalid = report_problems(kind, report)
        problems += invalid
        if invalid:
            report = None
    findings: list[Finding] = []
    if report is not None:
        findings = pip_findings(report) if kind == "pip" else npm_findings(report)
    left = unignored(findings, ignored)
    for line in problems + [f"vulnerable: {finding}" for finding in left]:
        print(f"check_audit[{kind}]: {line}", file=sys.stderr)
    if problems or left:
        return 1
    print(f"check_audit[{kind}]: OK ({len(findings)} finding(s), all ignored with a reason)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
