"""Scrubbing personal data and secrets out of log text (#105), on top of the key-based
redaction in crm.core.logging.

- Email addresses (Unicode and IDN included) -> `[email]`
- Personnummer-shaped values (YYMMDD-NNNN, YYYYMMDDNNNN, ...) -> `[pnr]`
- Bearer tokens, public API keys (`algcrm_...`, #135) and base64url runs of 32+
  characters (not UUIDs) -> `[token]`
- psycopg errors: only sqlstate, constraint and table, never the DETAIL line
  (`Key (email)=(...) already exists`) or the CONTEXT.
- Microsoft Graph errors: `log_graph_error(response)` logs status, error code and the
  request ids, never a request or response body.
"""

import logging
import re
import traceback
from types import TracebackType
from typing import Any

EMAIL = "[email]"
PNR = "[pnr]"
TOKEN = "[token]"  # noqa: S105 - the placeholder, not a secret

# \w is Unicode-aware for str patterns: åsa.öberg@exempel.example, IDN domains, punycode.
_EMAIL_RE = re.compile(r"[\w.%+\-']+@[\w\-]+(?:\.[\w\-]+)+")
# A date-shaped personnummer or samordningsnummer, not part of a longer id (UUIDs, hashes).
_PNR_RE = re.compile(r"(?<![\w-])(?:19|20)?\d{6}[-+]?\d{4}(?![\w-])")
_BEARER_RE = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+")
_API_KEY_RE = re.compile(r"algcrm_[0-9A-Za-z]{8}_[0-9A-Za-z]{43}")
_LONG_RUN_RE = re.compile(r"(?<![\w-])[A-Za-z0-9_-]{32,}(?![\w-])")
_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_HEX_RE = re.compile(r"^[0-9a-fA-F]+$")


def _token(match: re.Match[str]) -> str:
    value = match.group(0)
    # Ids and digests are safe to log and needed to debug.
    if _UUID_RE.match(value) or _HEX_RE.match(value):
        return value
    # Long identifiers (snake_case function names, CamelCase classes) stay readable in
    # tracebacks; tokens mix upper case and digits.
    if not (any(c.isupper() for c in value) and any(c.isdigit() for c in value)):
        return value
    return TOKEN


def scrub(text: str) -> str:
    """Replace email addresses, personnummer and tokens in free text."""
    text = _EMAIL_RE.sub(EMAIL, text)
    text = _BEARER_RE.sub(f"Bearer {TOKEN}", text)
    text = _API_KEY_RE.sub(TOKEN, text)
    text = _LONG_RUN_RE.sub(_token, text)
    return _PNR_RE.sub(PNR, text)


def describe_db_error(error: BaseException) -> str:
    """`psycopg.errors.UniqueViolation sqlstate=23505 constraint=... table=...`: what a
    database error was, without the values it quotes."""
    diag = getattr(error, "diag", None)
    parts = [f"{type(error).__module__}.{type(error).__name__}"]
    for label, attr in (
        ("sqlstate", "sqlstate"),
        ("constraint", "constraint_name"),
        ("table", "table_name"),
    ):
        value = getattr(diag, attr, None) if diag is not None else None
        if value:
            parts.append(f"{label}={value}")
    return " ".join(parts)


def _is_db_error(error: BaseException) -> bool:
    return any(cls.__module__.startswith("psycopg") for cls in type(error).__mro__)


def _exception_line(error: BaseException) -> str:
    if _is_db_error(error):
        return describe_db_error(error)
    message = str(error)
    name = f"{type(error).__module__}.{type(error).__name__}"
    return f"{name}: {scrub(message)}" if message else name


def format_exception_safely(
    exc_info: tuple[type[BaseException], BaseException, TracebackType | None],
) -> str:
    """A traceback whose exception lines are scrubbed; database errors keep only their
    sqlstate, constraint and table. Frames (file, line, code) are kept."""
    _, error, tb = exc_info
    chain: list[tuple[BaseException, TracebackType | None, str]] = []
    seen: set[int] = set()
    current: BaseException | None = error
    trace = tb
    link = ""
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        chain.append((current, trace, link))
        if current.__cause__ is not None:
            link = "The above exception was the direct cause of the following exception:"
            current = current.__cause__
        elif current.__context__ is not None and not current.__suppress_context__:
            link = "During handling of the above exception, another exception occurred:"
            current = current.__context__
        else:
            current = None
        trace = current.__traceback__ if current is not None else None
    lines: list[str] = []
    for exc, exc_tb, joining in reversed(chain):
        if lines and joining:
            lines.append(f"\n{joining}\n\n")
        lines.append("Traceback (most recent call last):\n")
        lines.extend(traceback.format_tb(exc_tb))
        lines.append(_exception_line(exc) + "\n")
    return scrub("".join(lines)).rstrip("\n")


def log_graph_error(logger: logging.Logger, response: Any, *, event: str = "graph error") -> None:
    """Log a failed Microsoft Graph call (an httpx.Response): status, Graph error code,
    `request-id`, `client-request-id` and `Retry-After` only, never a body (it can hold
    subjects, addresses and message text)."""
    code = None
    try:
        payload = response.json()
        if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
            code = payload["error"].get("code")
    except Exception:  # not JSON: the code stays unknown
        code = None
    headers = response.headers
    logger.warning(
        event,
        extra={
            "status": response.status_code,
            "graph_code": code,
            "graph_request_id": headers.get("request-id"),
            "graph_client_request_id": headers.get("client-request-id"),
            "retry_after": headers.get("Retry-After"),
        },
    )
