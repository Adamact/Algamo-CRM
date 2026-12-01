"""Email addresses (#53): lower case; `mailto:` and `<>` stripped; extracted from
`Anna Svensson <anna@example.com>`; several addresses split on `;`, `,` or whitespace.
IDN domains are compared in punycode (`idna`) and displayed in Unicode."""

import re

import idna

from crm.normalize.result import Issue, NormalizeResult
from crm.normalize.text import clean

_ANGLE = re.compile(r"<([^<>]+)>")
_LOCAL = re.compile(r"^[a-z0-9.!#$%&'*+/=?^_`{|}~-]+$")


def _ascii_domain(domain: str) -> str | None:
    domain = domain.rstrip(".")
    try:
        ascii_domain = idna.encode(domain, uts46=True).decode("ascii")
    except idna.IDNAError:
        return None
    labels = ascii_domain.split(".")
    if len(labels) < 2 or not all(labels):
        return None
    return ascii_domain


def _one(raw: str) -> str | None:
    """The comparable (punycode) form of one address, or None."""
    text = raw.strip().strip("<>").strip()
    if text.lower().startswith("mailto:"):
        text = text[7:]
    text = text.split("?", 1)[0]
    if text.count("@") != 1:
        return None
    local, domain = text.lower().rsplit("@", 1)
    if not local or len(local) > 64 or not _LOCAL.match(local) or ".." in local:
        return None
    if local.startswith(".") or local.endswith("."):
        return None
    ascii_domain = _ascii_domain(domain)
    if ascii_domain is None:
        return None
    return f"{local}@{ascii_domain}"


def display_email(address: str) -> str:
    """An address with its domain in Unicode (`anna@xn--exmpel-ova.example` ->
    `anna@exämpel.example`)."""
    local, _, domain = address.rpartition("@")
    try:
        return f"{local}@{idna.decode(domain)}"
    except idna.IDNAError:
        return address


def normalize_emails(value: str | None) -> NormalizeResult[tuple[str, ...]]:
    """Every address in the text, in comparable form; unparsable parts are reported."""
    if value is None:
        return NormalizeResult(None)
    text = clean(str(value))
    if not text:
        return NormalizeResult(None)
    candidates: list[str] = []
    for part in re.split(r"[;,]", text):
        bracketed = _ANGLE.findall(part)
        candidates += bracketed or [token for token in part.split() if token]
    found: list[str] = []
    issues: list[Issue] = []
    for candidate in candidates:
        if "@" not in candidate:
            continue  # the name part of "Anna Svensson <anna@...>" split on spaces
        address = _one(candidate)
        if address is None:
            issues.append(Issue("invalid_email", "error", {}))
        elif address not in found:
            found.append(address)
    if not found and not issues:
        issues.append(Issue("invalid_email", "error", {}))
    return NormalizeResult(tuple(found) or None, tuple(issues))


def normalize_email(value: str | None) -> NormalizeResult[str]:
    """One address (the first, when several are given; `several_emails` warns)."""
    result = normalize_emails(value)
    if result.value is None:
        return NormalizeResult(None, result.issues)
    issues = list(result.issues)
    if len(result.value) > 1:
        issues.append(Issue("several_emails", "warning", {"count": len(result.value)}))
    return NormalizeResult(result.value[0], tuple(issues))
