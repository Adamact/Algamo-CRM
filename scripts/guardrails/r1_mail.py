"""R1 never send email: no send scopes or send endpoints, no mail-sending libraries
(#5, extended in #68). Every finding links to docs/email/never-send.md.

Rules:
- `r1-scope-name`: a scope that can send mail (Microsoft Mail.Send and Mail.Send.Shared,
  the calendar write scopes, which send invitations as the user,
  Gmail send/compose/modify, the full Gmail scope as an exact string, any `/.default`).
  Gmail web links such as the inbox or the compose window stay allowed.
- `r1-send-endpoint`: a send call (Graph `/sendMail`, `/messages/{id}/send`, `/reply`,
  `/replyAll`, `/forward`; Gmail `/messages/send`, `/drafts/send`, `messages.send`,
  `drafts.send`).
- `r1-gmail-api`: the Gmail API under `src/` outside `src/crm/mail/google/`, the one
  package allowed to call it: its own host `gmail.googleapis.com` and the shared one
  (`www.googleapis.com/gmail/`, `/upload/gmail/`, `/batch/gmail/`), and only for the metadata
  reads of #125 (#124, docs/adr/0004-gmail-scopes.md). Its send calls stay forbidden there
  too (`r1-send-endpoint`).
- `r1-esp-send-endpoint`: an email-marketing service call that sends, schedules or triggers
  email (Brevo campaigns, `/smtp/`, SMS, WhatsApp, invitations, events; MailerLite
  campaigns, automations, batch). The ESP client may only manage contacts and lists (#140).
- `r1-smtp`: SMTP (`smtplib`, `aiosmtplib`, `smtp://`, `SMTP_SSL(`, and an SMTP client
  made by its class, `SMTP(`, `smtplib.SMTP(`, `SMTP_LTS(`: #126 adds IMAP, which must
  stay the only mail protocol), mail-sending libraries (also in an `import a, b` list or
  loaded by name) and an AWS SES client.
- `r1-send-dependency`: a mail-sending package in pyproject.toml or frontend/package.json.

The forbidden scopes and endpoints come from crm.security.forbidden_scopes, the list the
app checks at runtime too, so the two never drift apart. Markdown is not scanned: the docs
name the scopes to explain them. The i18n catalogs and the runtime guard module may name
scopes (UI and IT copy say the app never asks for them), but every other rule applies.
"""

from __future__ import annotations

import json
import re
import tomllib

from crm.security.forbidden_scopes import (
    FORBIDDEN_ESP_ENDPOINTS,
    FORBIDDEN_MAIL_ENDPOINTS,
    FORBIDDEN_MAIL_SCOPES,
)

from .core import Finding, Repo, SourceFile, path_matches

DOC = "see docs/email/never-send.md"

# Code and config where the rules apply.
SCOPE = (
    "src/*",
    "frontend/src/*",
    "scripts/*",
    "tests/*",
    "deploy/*",
    "pyproject.toml",
    "frontend/package.json",
    ".env.example",
)
# The single place allowed to name the forbidden scopes, plus this rule set and samples.
SKIP = (
    "src/crm/security/forbidden_scopes.py",
    "scripts/guardrails/*",
    "*.md",
)
# May state which scopes the app never requests; still scanned for the other rules.
SCOPE_NAME_ALLOWED = (
    "frontend/src/i18n/*",
    "src/crm/mail/guards.py",
)

FORBIDDEN_PYTHON_MODULES = (
    "smtplib",
    "aiosmtplib",
    "fastapi_mail",
    "sendgrid",
    "resend",
    "postmarker",
    "mailjet_rest",
    "yagmail",
    "anymail",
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
    "django-anymail",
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

FULL_GMAIL_SCOPE = "https://mail.google.com/"

# The Gmail API: only the Google package may call it (#124).
GMAIL_API_ALLOWED = ("src/crm/mail/google/*",)
# Its own host, and the same REST API on the shared host (`www.googleapis.com/gmail/v1/`,
# uploads and batches). Scope names (`googleapis.com/auth/gmail.*`) are not API calls.
_GMAIL_API_RE = re.compile(
    r"\bgmail\.googleapis\.com\b|\bgoogleapis\.com/(?:upload/|batch/)?gmail/", re.IGNORECASE
)


def _scope_pattern(scope: str) -> str:
    if scope == FULL_GMAIL_SCOPE:
        # Only the scope itself, ended by a quote, whitespace or the end of the line:
        # links into Gmail (".../mail/u/0/#drafts", ".../mail/?view=cm...") are fine.
        return re.escape(scope) + r"(?=[\"'`\s]|$)"
    if scope.endswith("/.default"):
        return r"/\.default\b"
    # A whole scope name: "Mail.Send" but not "Mail.Sender" or "gmail.sendgrid".
    return r"(?<![\w.])" + re.escape(scope) + r"(?![\w])"


_SCOPE_RE = re.compile(
    "|".join(f"(?:{_scope_pattern(s)})" for s in FORBIDDEN_MAIL_SCOPES), re.IGNORECASE
)
_ENDPOINT_RE = re.compile("|".join(f"(?:{p})" for p in FORBIDDEN_MAIL_ENDPOINTS), re.IGNORECASE)
_ESP_ENDPOINT_RE = re.compile("|".join(f"(?:{p})" for p in FORBIDDEN_ESP_ENDPOINTS), re.IGNORECASE)
_MODULE = r"(?<![\w.])(" + "|".join(FORBIDDEN_PYTHON_MODULES) + r")(?!\w)"
_IMPORT_RE = re.compile(
    # `from smtplib import SMTP`, `import smtplib`, `import ssl, smtplib as s`, and the
    # module loaded by name: `__import__("smtplib")`, `import_module("smtplib")`.
    r"^[ \t]*from[ \t]+"
    + _MODULE
    + r"|^[ \t]*import[ \t]+[^\n#]*?"
    + _MODULE
    + r"|\b(?:__import__|import_module)\(\s*[\"']"
    + _MODULE,
    re.MULTILINE,
)
_SMTP_RE = re.compile(r"\bsmtps?://|\bSMTP_SSL\s*\(", re.IGNORECASE)
# An SMTP client constructed by its class name (case-sensitive and directly followed by
# the parenthesis: prose such as "aldrig SMTP (R1)" or `"smtp"` as a word stays allowed).
_SMTP_CALL_RE = re.compile(r"(?<![\w])SMTP(?:_LTS)?\(")
_SES_RE = re.compile(r"""client\(\s*["']sesv?2?["']""")
_REQUIREMENT_NAME_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")


def _in_scope(f: SourceFile) -> bool:
    return path_matches(f.path, SCOPE) and not path_matches(f.path, SKIP)


def _finding(rule: str, f: SourceFile, line: int, message: str, value: str) -> Finding:
    return Finding(rule, f.path, line, f"{message} (R1: the CRM never sends email; {DOC})", value)


def _strings(f: SourceFile) -> list[Finding]:
    findings = []
    names_allowed = path_matches(f.path, SCOPE_NAME_ALLOWED)
    gmail_api_checked = f.path.startswith("src/") and not path_matches(f.path, GMAIL_API_ALLOWED)
    for number, line in f.lines():
        if not names_allowed:
            for match in _SCOPE_RE.finditer(line):
                findings.append(
                    _finding(
                        "r1-scope-name",
                        f,
                        number,
                        f"send-capable scope '{match.group(0)}' (import FORBIDDEN_MAIL_SCOPES"
                        " from crm.security.forbidden_scopes instead of naming it)",
                        match.group(0),
                    )
                )
        for match in _ENDPOINT_RE.finditer(line):
            value = match.group(0)
            findings.append(_finding("r1-send-endpoint", f, number, f"send call '{value}'", value))
        for match in _ESP_ENDPOINT_RE.finditer(line):
            value = match.group(0)
            findings.append(
                _finding("r1-esp-send-endpoint", f, number, f"ESP send call '{value}'", value)
            )
        smtp = list(_SMTP_RE.finditer(line))
        smtp += [m for m in _SMTP_CALL_RE.finditer(line) if not _overlaps(m, smtp)]
        for match in smtp:
            value = match.group(0)
            findings.append(_finding("r1-smtp", f, number, f"SMTP '{value}'", value))
        if gmail_api_checked:
            for match in _GMAIL_API_RE.finditer(line):
                value = match.group(0)
                findings.append(
                    _finding(
                        "r1-gmail-api",
                        f,
                        number,
                        f"Gmail API '{value}' outside src/crm/mail/google/ (ADR 0004)",
                        value,
                    )
                )
    return findings


def _overlaps(match: re.Match[str], others: list[re.Match[str]]) -> bool:
    return any(match.start() < o.end() and o.start() < match.end() for o in others)


def _python_imports(f: SourceFile) -> list[Finding]:
    if f.suffix != ".py" or f.text is None:
        return []
    findings = []
    for match in _IMPORT_RE.finditer(f.text):
        line = f.text.count("\n", 0, match.start()) + 1
        module = next(group for group in match.groups() if group)
        findings.append(
            _finding("r1-smtp", f, line, f"mail-sending module '{module}' imported", module)
        )
    for match in _SES_RE.finditer(f.text):
        line = f.text.count("\n", 0, match.start()) + 1
        findings.append(_finding("r1-smtp", f, line, "AWS SES client created", match.group(0)))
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
                _finding(
                    "r1-send-dependency",
                    f,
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
                    _finding(
                        "r1-send-dependency",
                        f,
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
