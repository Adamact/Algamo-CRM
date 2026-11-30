"""R1 never send email: no send scopes or send endpoints, no mail-sending libraries.

The forbidden scopes and endpoints come from crm.security.forbidden_scopes, the same list
the app checks at runtime, so the two can never drift apart.
"""

from __future__ import annotations

import json
import re
import tomllib

from crm.security.forbidden_scopes import FORBIDDEN_MAIL_ENDPOINTS, FORBIDDEN_MAIL_SCOPES

from .core import Finding, Repo, SourceFile, path_matches

# Code and config where the string rules apply (Markdown is excluded: docs explain R1).
SCOPE = (
    "src/*",
    "frontend/src/*",
    "scripts/*",
    "tests/*",
    "deploy/*",
    "pyproject.toml",
    "frontend/package.json",
)
# The single place allowed to name the forbidden scopes, plus this rule set and samples.
SKIP = (
    "src/crm/security/forbidden_scopes.py",
    "scripts/guardrails/*",
    "*.md",
)

FORBIDDEN_PYTHON_MODULES = (
    "smtplib",
    "aiosmtplib",
    "fastapi_mail",
    "sendgrid",
    "resend",
    "postmarker",
    "mailjet_rest",
)
FORBIDDEN_PYTHON_PACKAGES = (
    "aiosmtplib",
    "fastapi-mail",
    "sendgrid",
    "resend",
    "postmarker",
    "mailjet-rest",
    "yagmail",
    "redmail",
    "emails",
)
FORBIDDEN_NPM_PACKAGES = (
    "nodemailer",
    "resend",
    "@sendgrid/mail",
    "postmark",
    "mailgun.js",
    "emailjs",
    "@emailjs/browser",
)

_STRING_PATTERNS = [
    *(re.escape(scope) for scope in FORBIDDEN_MAIL_SCOPES),
    *FORBIDDEN_MAIL_ENDPOINTS,
]
_STRING_RE = re.compile("|".join(f"(?:{p})" for p in _STRING_PATTERNS), re.IGNORECASE)
_IMPORT_RE = re.compile(
    r"^\s*(?:import|from)\s+(" + "|".join(FORBIDDEN_PYTHON_MODULES) + r")\b", re.MULTILINE
)
_SES_RE = re.compile(r"""client\(\s*["']sesv?2?["']""")
_REQUIREMENT_NAME_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")


def _in_scope(f: SourceFile) -> bool:
    return path_matches(f.path, SCOPE) and not path_matches(f.path, SKIP)


def _strings(f: SourceFile) -> list[Finding]:
    findings = []
    for number, line in f.lines():
        for match in _STRING_RE.finditer(line):
            findings.append(
                Finding(
                    "r1-mail-strings",
                    f.path,
                    number,
                    f"send scope or send endpoint '{match.group(0)}' (R1: the CRM never sends "
                    "email; use FORBIDDEN_MAIL_SCOPES from crm.security.forbidden_scopes)",
                    match.group(0),
                )
            )
    return findings


def _python_imports(f: SourceFile) -> list[Finding]:
    if f.suffix != ".py" or f.text is None:
        return []
    findings = []
    for match in _IMPORT_RE.finditer(f.text):
        line = f.text.count("\n", 0, match.start()) + 1
        findings.append(
            Finding(
                "r1-mail-imports",
                f.path,
                line,
                f"mail-sending module '{match.group(1)}' imported",
                match.group(1),
            )
        )
    for match in _SES_RE.finditer(f.text):
        line = f.text.count("\n", 0, match.start()) + 1
        findings.append(
            Finding("r1-mail-imports", f.path, line, "AWS SES client created", match.group(0))
        )
    return findings


def _normalize_package(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _pyproject(f: SourceFile) -> list[Finding]:
    if f.path != "pyproject.toml" or f.text is None:
        return []
    data = tomllib.loads(f.text)
    requirements: list[str] = list(data.get("project", {}).get("dependencies", []))
    for group in data.get("project", {}).get("optional-dependencies", {}).values():
        requirements += group
    for group in data.get("dependency-groups", {}).values():
        requirements += [r for r in group if isinstance(r, str)]
    forbidden = {_normalize_package(p) for p in FORBIDDEN_PYTHON_PACKAGES}
    findings = []
    for requirement in requirements:
        match = _REQUIREMENT_NAME_RE.match(requirement)
        if match and _normalize_package(match.group(1)) in forbidden:
            findings.append(
                Finding(
                    "r1-mail-dependencies",
                    f.path,
                    _line_of(f.text, requirement),
                    f"mail-sending dependency '{match.group(1)}'",
                    match.group(1),
                )
            )
    return findings


def _package_json(f: SourceFile) -> list[Finding]:
    if f.path != "frontend/package.json" or f.text is None:
        return []
    data = json.loads(f.text)
    findings = []
    for section in (
        "dependencies",
        "devDependencies",
        "optionalDependencies",
        "peerDependencies",
    ):
        for name in data.get(section, {}):
            if name in FORBIDDEN_NPM_PACKAGES:
                findings.append(
                    Finding(
                        "r1-mail-dependencies",
                        f.path,
                        _line_of(f.text, f'"{name}"'),
                        f"mail-sending npm package '{name}' in {section}",
                        name,
                    )
                )
    return findings


def _line_of(text: str, needle: str) -> int:
    index = text.find(needle)
    return text.count("\n", 0, index) + 1 if index >= 0 else 0


def check(repo: Repo) -> list[Finding]:
    findings: list[Finding] = []
    for f in repo.scannable():
        if not _in_scope(f):
            continue
        findings += _strings(f)
        findings += _python_imports(f)
        findings += _pyproject(f)
        findings += _package_json(f)
    return findings
