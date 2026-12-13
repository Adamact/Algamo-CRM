"""The IMAP client (#126): stdlib `imaplib` over implicit TLS, synchronous. Callers run each
whole session (connect, act, log out) in a worker thread with `asyncio.to_thread`, one
session per mailbox at a time.

Never sends (R1): IMAP cannot send mail, and this client only knows the commands the CRM
needs to read headers and append a draft. Any other command (STORE, COPY, MOVE, EXPUNGE,
and the URLAUTH/BURL family some servers use to submit mail) raises before anything is
written to the socket. SMTP is not configured, stored or used anywhere.

- **TLS** is implicit (port 993 by default) and verified against the public CAs with the
  host name, like a browser. Development and tests may pin the local GreenMail server's
  certificate instead (`IMAP_PINNED_CERT_FILE`, refused in production).
- **Where it connects**: the host is resolved first and every address must be public
  (crm.webhooks.ssrf), unless `IMAP_ALLOW_PRIVATE_HOSTS` (refused in production). The
  connection goes to the checked address, with the host name for TLS, so a DNS answer
  that changes in between cannot point it at the CRM's own services.
- **Headers only**: `fetch_headers` asks for `BODY.PEEK[HEADER.FIELDS (...)]`, a fixed
  list of header fields; a message body is never requested.
- **Secrets**: the password is never logged, never part of an exception or a repr.
"""

import asyncio
import contextlib
import imaplib
import re
import socket
import ssl
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from crm.core.config import Settings
from crm.mail.imap import utf7
from crm.webhooks.ssrf import is_public

DEFAULT_PORT = 993
TIMEOUT_SECONDS = 30.0
# The commands a session may send; everything else raises (R1, see the module docstring).
ALLOWED_COMMANDS = frozenset(
    {"CAPABILITY", "LOGIN", "LIST", "EXAMINE", "UID", "APPEND", "NOOP", "LOGOUT"}
)
ALLOWED_UID_COMMANDS = frozenset({"SEARCH", "FETCH"})
# The header fields the poll reads: who, when, which thread, and what kind of message
# (auto-replies and bounces, #82). Never a body.
HEADER_FIELDS = (
    "FROM",
    "TO",
    "CC",
    "SUBJECT",
    "DATE",
    "MESSAGE-ID",
    "IN-REPLY-TO",
    "REFERENCES",
    "AUTO-SUBMITTED",
    "PRECEDENCE",
    "X-AUTOREPLY",
    "X-AUTORESPOND",
    "CONTENT-TYPE",
    "X-ALGAMO-CRM-DRAFT-ID",
)
FETCH_ITEMS = f"(UID FLAGS INTERNALDATE BODY.PEEK[HEADER.FIELDS ({' '.join(HEADER_FIELDS)})])"
FETCH_CHUNK = 100
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_LIST_RE = re.compile(
    rb'^\((?P<flags>[^)]*)\)\s+(?P<delim>"(?:[^"\\]|\\.)*"|NIL)\s+(?P<name>.*)$', re.IGNORECASE
)
_LITERAL_RE = re.compile(rb"\{\d+\+?\}$")
_UID_RE = re.compile(rb"\bUID (\d+)")
_FLAGS_RE = re.compile(rb"\bFLAGS \(([^)]*)\)")
_APPENDUID_RE = re.compile(rb"\[APPENDUID (\d+) (\d+)\]", re.IGNORECASE)


class ImapError(Exception):
    """A failed IMAP session. `code` is what the API and the sync state store:
    `unreachable`, `timeout`, `tls_failed`, `auth_failed`, `private_address`,
    `unresolvable`, `folder_missing` or `protocol`. Never carries a password."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class ForbiddenImapCommand(RuntimeError):
    """A command outside ALLOWED_COMMANDS (R1)."""


@dataclass(frozen=True)
class ImapAccount:
    host: str
    port: int
    username: str
    password: str = field(repr=False)


@dataclass(frozen=True)
class Folder:
    """One folder of the LIST answer: the server's (modified UTF-7) name and the decoded
    name people see, with its attributes (`\\Drafts`, `\\Sent`, `\\Noselect`, ...)."""

    raw: str
    name: str
    flags: tuple[str, ...] = ()
    delimiter: str | None = None

    @property
    def selectable(self) -> bool:
        return not {f.lower() for f in self.flags} & {"\\noselect", "\\nonexistent"}


@dataclass(frozen=True)
class FetchedHeaders:
    uid: int
    flags: tuple[str, ...]
    internal_date: datetime | None
    header: bytes = field(repr=False)


@dataclass(frozen=True)
class FolderStatus:
    uid_validity: int | None
    uid_next: int | None


# --- connection --------------------------------------------------------------------------


def tls_context(settings: Settings) -> ssl.SSLContext:
    """Verified TLS: the public CAs and the host name, or the pinned development cert."""
    if settings.imap_pinned_cert_file is not None:
        context = ssl.create_default_context(cafile=str(settings.imap_pinned_cert_file))
        # A self-signed test certificate names no host; its chain is still verified.
        context.check_hostname = False
        return context
    return ssl.create_default_context()


async def resolve(host: str, port: int, settings: Settings) -> str:
    """The address to connect to: the host's first address once every address it
    resolves to is public (or private hosts are allowed in development)."""
    name = host.strip().rstrip(".").lower()
    if not name:
        raise ImapError("unresolvable")
    if not settings.imap_allow_private_hosts and (
        name == "localhost" or name.endswith((".localhost", ".local", ".internal"))
    ):
        raise ImapError("private_address")
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(name, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        raise ImapError("unresolvable") from None
    addresses = sorted({str(info[4][0]) for info in infos})
    if not addresses:
        raise ImapError("unresolvable")
    if not settings.imap_allow_private_hosts and not all(is_public(a) for a in addresses):
        raise ImapError("private_address")
    return addresses[0]


class _GuardedImap(imaplib.IMAP4_SSL):
    """IMAP4_SSL that connects to the checked address and refuses every command the CRM
    does not use (R1)."""

    def __init__(
        self, host: str, port: int, *, address: str, context: ssl.SSLContext, timeout: float
    ) -> None:
        self._address = address
        super().__init__(host, port, ssl_context=context, timeout=timeout)

    def _create_socket(self, timeout: float | None) -> socket.socket:
        sock = socket.create_connection((self._address, self.port), timeout)
        return self.ssl_context.wrap_socket(sock, server_hostname=self.host)

    def _command(self, name: str, *args: Any) -> Any:
        if name.upper() not in ALLOWED_COMMANDS:
            raise ForbiddenImapCommand(f"IMAP {name} is not allowed (R1)")
        return super()._command(name, *args)


def quote(value: str) -> str:
    """An IMAP quoted string."""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _unquote(value: bytes) -> str:
    text = value.decode("utf-8", "replace")
    if len(text) >= 2 and text[0] == text[-1] == '"':
        return re.sub(r"\\(.)", r"\1", text[1:-1])
    return text


def search_date(day: date) -> str:
    """`SINCE` takes dd-Mon-yyyy with English month names, whatever the locale."""
    return f"{day.day:02d}-{_MONTHS[day.month - 1]}-{day.year}"


class ImapSession:
    """One logged-in session. Use as a context manager; it always logs out."""

    def __init__(self, conn: _GuardedImap) -> None:
        self._conn = conn

    @classmethod
    def open(
        cls,
        account: ImapAccount,
        address: str,
        context: ssl.SSLContext,
        timeout: float = TIMEOUT_SECONDS,
    ) -> "ImapSession":
        try:
            conn = _GuardedImap(
                account.host, account.port, address=address, context=context, timeout=timeout
            )
        except ssl.SSLCertVerificationError:
            raise ImapError("tls_failed") from None
        except ssl.SSLError:
            raise ImapError("tls_failed") from None
        except TimeoutError:
            raise ImapError("unreachable") from None
        except (OSError, imaplib.IMAP4.error):
            raise ImapError("unreachable") from None
        session = cls(conn)
        try:
            session._login(account.username, account.password)
        except BaseException:
            session.close()
            raise
        return session

    def _login(self, username: str, password: str) -> None:
        try:
            if username.isascii() and password.isascii():
                self._conn.login(quote(username), password)
            else:
                # Non-ASCII in a quoted string is not IMAP4rev1: send the password as a
                # literal of UTF-8 octets, the user name UTF-8 encoded.
                self._conn._encoding = "utf-8"  # type: ignore[attr-defined]
                self._conn.literal = password.encode("utf-8")
                typ, _data = self._conn._simple_command("LOGIN", quote(username))
                if typ != "OK":
                    raise imaplib.IMAP4.error("login failed")
                self._conn.state = "AUTH"
        except imaplib.IMAP4.abort:
            raise ImapError("protocol") from None
        except imaplib.IMAP4.error:
            raise ImapError("auth_failed") from None
        except TimeoutError:
            raise ImapError("timeout") from None
        except OSError:
            raise ImapError("unreachable") from None

    def __enter__(self) -> "ImapSession":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def close(self) -> None:
        with contextlib.suppress(Exception):  # the session is over either way
            self._conn.logout()

    @property
    def capabilities(self) -> frozenset[str]:
        return frozenset(str(c).upper() for c in self._conn.capabilities)

    def _run(self, call: Any, *args: Any) -> tuple[str, list[Any]]:
        try:
            typ, data = call(*args)
        except imaplib.IMAP4.abort:
            raise ImapError("protocol") from None
        except imaplib.IMAP4.error:
            raise ImapError("protocol") from None
        except TimeoutError:
            raise ImapError("timeout") from None
        except OSError:
            raise ImapError("unreachable") from None
        return typ, list(data or [])

    # --- folders --------------------------------------------------------------------

    def list_folders(self) -> list[Folder]:
        if "SPECIAL-USE" in self.capabilities:
            # RFC 6154: ask for the special-use attributes explicitly.
            typ, data = self._run(
                self._conn._simple_command, "LIST", '""', '"*"', "RETURN", "(SPECIAL-USE)"
            )
            if typ == "OK":
                typ, data = self._conn._untagged_response(typ, data, "LIST")
        else:
            typ, data = self._run(self._conn.list, '""', '"*"')
        if typ != "OK":
            raise ImapError("protocol")
        return parse_list(data)

    def examine(self, raw_name: str) -> FolderStatus:
        """Open a folder read-only; NO means it does not exist (any more)."""
        typ, _data = self._run(self._conn.select, quote(raw_name), True)
        if typ != "OK":
            raise ImapError("folder_missing")

        def number(key: str) -> int | None:
            _typ, values = self._conn.response(key)
            for value in values or []:
                if value is not None and str(value, "ascii", "replace").strip().isdigit():
                    return int(value)
            return None

        return FolderStatus(uid_validity=number("UIDVALIDITY"), uid_next=number("UIDNEXT"))

    # --- reading --------------------------------------------------------------------

    def _uid(self, command: str, *args: str) -> tuple[str, list[Any]]:
        if command.upper() not in ALLOWED_UID_COMMANDS:
            raise ForbiddenImapCommand(f"IMAP UID {command} is not allowed (R1)")
        return self._run(self._conn.uid, command, *args)

    def search(self, *criteria: str) -> list[int]:
        typ, data = self._uid("SEARCH", *criteria)
        if typ != "OK":
            raise ImapError("protocol")
        found: list[int] = []
        for chunk in data:
            if isinstance(chunk, bytes):
                found += [int(n) for n in chunk.split() if n.isdigit()]
        return sorted(set(found))

    def uids_since(self, day: date) -> list[int]:
        return self.search("SINCE", search_date(day))

    def uids_after(self, last_uid: int) -> list[int]:
        """UIDs above `last_uid` (`n:*` always names the highest message too: filtered)."""
        return [uid for uid in self.search("UID", f"{last_uid + 1}:*") if uid > last_uid]

    def fetch_headers(self, uids: Sequence[int]) -> list[FetchedHeaders]:
        found: list[FetchedHeaders] = []
        for start in range(0, len(uids), FETCH_CHUNK):
            chunk = ",".join(str(uid) for uid in uids[start : start + FETCH_CHUNK])
            typ, data = self._uid("FETCH", chunk, FETCH_ITEMS)
            if typ != "OK":
                raise ImapError("protocol")
            found += parse_fetch(data)
        return found

    def find_by_header(self, name: str, value: str) -> list[int]:
        return self.search("HEADER", name, quote(value))

    # --- the one write: a draft -----------------------------------------------------

    def append_draft(self, raw_name: str, message: bytes) -> tuple[int, int] | None:
        """APPEND to the folder with the flags \\Draft \\Seen. Returns (UIDVALIDITY, UID)
        when the server says (UIDPLUS), else None."""
        typ, data = self._run(
            self._conn.append,
            quote(raw_name),
            r"(\Draft \Seen)",
            imaplib.Time2Internaldate(time.time()),
            message,
        )
        if typ != "OK":
            raise ImapError("folder_missing")
        for item in data:
            if isinstance(item, bytes) and (match := _APPENDUID_RE.search(item)):
                return int(match.group(1)), int(match.group(2))
        return None


def _flags(raw: bytes) -> tuple[str, ...]:
    return tuple(part.decode("ascii", "replace") for part in raw.split())


def parse_list(data: Iterable[Any]) -> list[Folder]:
    """LIST answer lines, a literal name arriving as (line, name) tuples."""
    folders: list[Folder] = []
    for item in data:
        if item is None:
            continue
        literal: bytes | None = None
        line = item
        if isinstance(item, tuple):
            line, literal = item[0], item[1]
        match = _LIST_RE.match(line.strip())
        if match is None:
            continue
        raw_name = match.group("name").strip()
        if literal is not None and _LITERAL_RE.search(raw_name):
            raw = literal.decode("utf-8", "replace")
        else:
            raw = _unquote(raw_name)
        delim = match.group("delim")
        folders.append(
            Folder(
                raw=raw,
                name=utf7.decode(raw),
                flags=_flags(match.group("flags")),
                delimiter=None if delim.upper() == b"NIL" else _unquote(delim),
            )
        )
    return folders


def parse_fetch(data: Iterable[Any]) -> list[FetchedHeaders]:
    """UID FETCH answers: (meta, header literal) tuples, with the rest of the meta line
    (FLAGS, INTERNALDATE after the literal) in the next bytes item."""
    records: list[tuple[bytes, bytes]] = []
    for item in data:
        if isinstance(item, tuple):
            records.append((item[0], item[1] or b""))
        elif isinstance(item, bytes) and records and item.strip() not in (b"", b")"):
            meta, header = records[-1]
            records[-1] = (meta + b" " + item, header)
    found: list[FetchedHeaders] = []
    for meta, header in records:
        uid = _UID_RE.search(meta)
        if uid is None:
            continue
        flags = _FLAGS_RE.search(meta)
        internal = imaplib.Internaldate2tuple(meta)
        found.append(
            FetchedHeaders(
                uid=int(uid.group(1)),
                flags=_flags(flags.group(1)) if flags else (),
                internal_date=(
                    datetime.fromtimestamp(time.mktime(internal), UTC) if internal else None
                ),
                header=header,
            )
        )
    return found


def open_session(account: ImapAccount, address: str, settings: Settings) -> ImapSession:
    return ImapSession.open(account, address, tls_context(settings))
