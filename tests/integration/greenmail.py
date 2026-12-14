"""GreenMail (#126): a local IMAP server for the IMAP tests, never a real mailbox.

`docker compose up -d greenmail` locally (docker-compose.yml), a service container in the
CI integration shards. GreenMail checks passwords; every test creates its own fictional
user through GreenMail's API (`CRM_TEST_GREENMAIL_API`, default 127.0.0.1:3880). Its
self-signed certificate names no host: the tests pin it (`IMAP_PINNED_CERT_FILE`) and
allow the private address (`IMAP_ALLOW_PRIVATE_HOSTS`), both refused in production.

Without a reachable GreenMail the IMAP tests are skipped, unless `CRM_REQUIRE_GREENMAIL`
is set (CI), where they fail instead.

`Mailbox` is the test's own view of a mailbox (stdlib imaplib, any command): it creates
folders, puts "sent" and "received" messages where a mail program would, and reads back
what the CRM appended. The CRM's client (crm.mail.imap.client) is not used for that.
"""

import imaplib
import json
import os
import socket
import ssl
import time
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from email import message_from_bytes, policy
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid
from pathlib import Path

import pytest

# The test runner's own knobs, not app settings.
_ENV = os.environ  # noqa: TID251 - where the test GreenMail runs, not a setting
HOST = _ENV.get("CRM_TEST_IMAP_HOST", "127.0.0.1")
PORT = int(_ENV.get("CRM_TEST_IMAP_PORT", "3993"))
REQUIRED = bool(_ENV.get("CRM_REQUIRE_GREENMAIL"))
API = _ENV.get("CRM_TEST_GREENMAIL_API", "http://127.0.0.1:3880")


def _api(method: str, path: str, body: dict[str, str] | None = None) -> None:
    request = urllib.request.Request(  # noqa: S310 - the local test server
        f"{API}{path}",
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json"},
        method=method,
    )
    with urllib.request.urlopen(request, timeout=10) as answer:  # noqa: S310
        answer.read()


def _reachable() -> bool:
    deadline = time.monotonic() + (60 if REQUIRED else 1)
    while True:
        try:
            with socket.create_connection((HOST, PORT), timeout=2):
                return True
        except OSError:
            if time.monotonic() > deadline:
                return False
            time.sleep(1)


def require_greenmail() -> None:
    if _reachable():
        return
    if REQUIRED:
        pytest.fail(f"GreenMail is not reachable on {HOST}:{PORT}")
    pytest.skip(f"GreenMail is not running on {HOST}:{PORT} (docker compose up -d greenmail)")


def pinned_certificate(directory: Path) -> Path:
    """GreenMail's own certificate, fetched over the wire, to pin."""
    pem = ssl.get_server_certificate((HOST, PORT))
    path = directory / "greenmail.pem"
    path.write_text(pem, encoding="ascii")
    return path


def _context(cert: Path) -> ssl.SSLContext:
    context = ssl.create_default_context(cafile=str(cert))
    context.check_hostname = False
    return context


@dataclass
class Mailbox:
    """One fictional GreenMail user."""

    address: str
    password: str
    cert: Path

    @classmethod
    def fresh(cls, cert: Path, name: str = "saga") -> "Mailbox":
        tag = uuid.uuid4().hex[:10]
        box = cls(f"{name}.{tag}@example.com", f"fiktivt-{tag}", cert)
        box.set_password(box.password)
        return box

    def set_password(self, password: str) -> None:
        """Create the user, or give it a new password as the email host would."""
        if password != self.password:
            _api("DELETE", f"/api/user/{self.address}")
        _api(
            "POST",
            "/api/user",
            {"email": self.address, "login": self.address, "password": password},
        )
        self.password = password

    def connect(self) -> imaplib.IMAP4_SSL:
        conn = imaplib.IMAP4_SSL(HOST, PORT, ssl_context=_context(self.cert), timeout=10)
        conn.login(self.address, self.password)
        return conn

    def create(self, *folders: str) -> None:
        conn = self.connect()
        try:
            for folder in folders:
                typ, _ = conn.create(f'"{folder}"')
                assert typ == "OK", folder
        finally:
            conn.logout()

    def append(self, folder: str, message: bytes | EmailMessage, flags: str = "") -> None:
        raw = message if isinstance(message, bytes) else message.as_bytes()
        conn = self.connect()
        try:
            typ, data = conn.append(f'"{folder}"', flags or None, None, raw)
            assert typ == "OK", data
        finally:
            conn.logout()

    def messages(self, folder: str) -> list[tuple[set[str], EmailMessage]]:
        """Every message in the folder, whole (the test may read bodies; the CRM never does)."""
        conn = self.connect()
        try:
            typ, _ = conn.select(f'"{folder}"', readonly=True)
            assert typ == "OK", folder
            typ, data = conn.uid("SEARCH", "ALL")
            found: list[tuple[set[str], EmailMessage]] = []
            for uid in (data[0] or b"").split():
                typ, parts = conn.uid("FETCH", uid.decode(), "(FLAGS BODY.PEEK[])")
                assert typ == "OK"
                meta, raw = parts[0]
                flags = set(imaplib.ParseFlags(meta) or ())
                parsed = message_from_bytes(raw, policy=policy.default)
                found.append(({f.decode() for f in flags}, parsed))  # type: ignore[misc]
            return found
        finally:
            conn.logout()


def message(
    *,
    from_: str,
    to: str,
    subject: str,
    message_id: str | None = None,
    in_reply_to: str | None = None,
    headers: dict[str, str] | None = None,
    when: datetime | None = None,
    body: str = "Hej!\n\nHälsningar",
) -> EmailMessage:
    """A message as a mail program would file it in Skickat or deliver it to the inbox."""
    msg = EmailMessage()
    msg["From"] = from_
    msg["To"] = to
    msg["Subject"] = subject
    msg["Date"] = format_datetime(when or datetime.now(UTC))
    msg["Message-ID"] = message_id or make_msgid(domain="example.com")
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = in_reply_to
    for name, value in (headers or {}).items():
        msg[name] = value
    msg.set_content(body)
    return msg
