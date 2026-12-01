"""Structured logging without personal data.

Every record passes a redaction filter: sensitive keys are replaced with ``[redacted]`` and
email addresses in messages and tracebacks with ``[email]``. Context ids (request, org,
user) come from contextvars and are opaque ids only. See docs/logging.md.
"""

import json
import logging
import re
import sys
from collections.abc import Mapping
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

from crm.core.config import Settings
from crm.core.scrub import format_exception_safely, scrub

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
org_id_var: ContextVar[str | None] = ContextVar("org_id", default=None)
user_id_var: ContextVar[str | None] = ContextVar("user_id", default=None)
# Set by the background worker for the duration of a job (crm.worker.job).
job_var: ContextVar[str | None] = ContextVar("job", default=None)
job_id_var: ContextVar[str | None] = ContextVar("job_id", default=None)

REDACTED = "[redacted]"
EMAIL_PLACEHOLDER = "[email]"

SENSITIVE_KEYS = frozenset(
    {
        "email",
        "emails",
        "name",
        "first_name",
        "last_name",
        "phone",
        "body",
        "subject",
        "body_preview",
        "display_name",
        "address",
        "secret",
        "x-forwarded-for",
        "password",
        "token",
        "access_token",
        "refresh_token",
        # Mailbox OAuth (#67): never in a log line.
        "id_token",
        "code_verifier",
        "client_secret",
        "code",
        "state",
        "cookie",
        "authorization",
    }
)

_EMAIL_RE = re.compile(r"[\w.%+\-']+@[\w\-]+(?:\.[\w\-]+)+", re.UNICODE)

# Attributes every LogRecord has; anything else on a record came from `extra=`.
_STANDARD_ATTRS = frozenset(
    vars(logging.LogRecord("", 0, "", 0, "", None, None)).keys()
    | {"message", "asctime", "taskName"}
)
_HANDLER_MARK = "_crm_handler"
# Extras whose key clashes with a LogRecord attribute (e.g. `name`) are kept here.
_SHADOWED = "_crm_shadowed"
# Internal keys and uvicorn's ANSI-coloured duplicate of the message.
_NOT_EXTRAS = frozenset({_SHADOWED, "color_message"})


class CrmLogger(logging.Logger):
    """Accepts `extra` keys that clash with LogRecord attributes (stdlib raises KeyError).

    `log.info("x", extra={"name": ...})` must not crash: it is stored aside and, as `name`
    is a sensitive key, logged as `[redacted]`.
    """

    def makeRecord(
        self,
        name: str,
        level: int,
        fn: str,
        lno: int,
        msg: object,
        args: Any,
        exc_info: Any,
        func: str | None = None,
        extra: Mapping[str, object] | None = None,
        sinfo: str | None = None,
    ) -> logging.LogRecord:
        shadowed: dict[str, object] = {}
        if extra:
            clashing = {k for k in extra if k in _STANDARD_ATTRS}
            shadowed = {k: extra[k] for k in clashing}
            extra = {k: v for k, v in extra.items() if k not in clashing}
        record = super().makeRecord(name, level, fn, lno, msg, args, exc_info, func, extra, sinfo)
        if shadowed:
            setattr(record, _SHADOWED, shadowed)
        return record


logging.setLoggerClass(CrmLogger)


def scrub_text(text: str) -> str:
    """Replace email addresses, personnummer and tokens in free text (crm.core.scrub)."""
    return scrub(text)


def redact(value: Any, key: str | None = None) -> Any:
    """Redact a value logged under `key`, recursing into dicts and lists."""
    if key is not None and key.lower() in SENSITIVE_KEYS:
        return REDACTED
    if isinstance(value, dict):
        return {k: redact(v, str(k)) for k, v in value.items()}
    if isinstance(value, list | tuple | set):
        return [redact(v) for v in value]
    if isinstance(value, str):
        return scrub_text(value)
    return value


class RedactionFilter(logging.Filter):
    """Scrubs every record before any formatter sees it."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = scrub_text(record.getMessage())
        record.args = None
        for key in list(vars(record)):
            if key not in _STANDARD_ATTRS:
                setattr(record, key, redact(getattr(record, key), key))
        if record.exc_info:
            # Database errors keep only sqlstate, constraint and table (#105).
            record.exc_text = format_exception_safely(record.exc_info)  # type: ignore[arg-type]
            record.exc_info = None
        if record.stack_info:
            record.stack_info = scrub_text(record.stack_info)
        return True


def _context() -> dict[str, str | None]:
    return {
        "request_id": request_id_var.get(),
        "org_id": org_id_var.get(),
        "user_id": user_id_var.get(),
        "job": job_var.get(),
        "job_id": job_id_var.get(),
    }


def _extras(record: logging.LogRecord) -> dict[str, Any]:
    extras = {k: v for k, v in vars(record).items() if k not in _STANDARD_ATTRS | _NOT_EXTRAS}
    extras.update(getattr(record, _SHADOWED, {}))
    return extras


class _StdoutHandler(logging.StreamHandler):  # type: ignore[type-arg]
    """Writes to whatever sys.stdout is at emit time (journald on the server)."""

    def __init__(self) -> None:
        super().__init__(sys.stdout)

    @property  # type: ignore[override]
    def stream(self) -> Any:
        return sys.stdout

    @stream.setter
    def stream(self, value: Any) -> None:
        pass


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for field, value in _context().items():
            if value is not None:
                entry[field] = value
        entry.update(_extras(record))
        if record.exc_text:
            entry["exc"] = record.exc_text
        if record.stack_info:
            entry["stack"] = record.stack_info
        return json.dumps(entry, ensure_ascii=False, default=str)


class ConsoleFormatter(logging.Formatter):
    """Human-readable format for local development."""

    def format(self, record: logging.LogRecord) -> str:
        ts = datetime.fromtimestamp(record.created).strftime("%H:%M:%S")
        fields = {k: v for k, v in _context().items() if v is not None} | _extras(record)
        tail = " ".join(f"{k}={v}" for k, v in fields.items())
        line = f"{ts} {record.levelname:<7} {record.name}: {record.getMessage()}"
        if tail:
            line = f"{line}  {tail}"
        if record.exc_text:
            line = f"{line}\n{record.exc_text}"
        return line


def configure_logging(settings: Settings) -> None:
    """Install one stdout handler on the root logger (idempotent)."""
    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, _HANDLER_MARK, False):
            root.removeHandler(handler)

    handler = _StdoutHandler()
    setattr(handler, _HANDLER_MARK, True)
    handler.addFilter(RedactionFilter())
    handler.setFormatter(JsonFormatter() if settings.log_format == "json" else ConsoleFormatter())
    root.addHandler(handler)
    root.setLevel(settings.log_level)

    # Uvicorn's access log includes query strings (OAuth code/state); our middleware
    # writes the access line instead.
    access = logging.getLogger("uvicorn.access")
    access.handlers.clear()
    access.propagate = False
    access.disabled = True
    for name in ("uvicorn", "uvicorn.error"):
        logging.getLogger(name).handlers.clear()
        logging.getLogger(name).propagate = True
    # HTTP client libraries log full request URLs at INFO/DEBUG, query strings (tokens,
    # OAuth codes) included.
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
