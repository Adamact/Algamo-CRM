"""Connecting an IMAP mailbox (#126): "Anslut via IMAP" on Inställningar → E-post.

1. `connect` validates the form (E-postadress, IMAP-server, Port, Användarnamn, Lösenord
   eller applösenord) and tests the connection: verified implicit TLS, LOGIN, LIST, and
   the Drafts folder (SPECIAL-USE `\\Drafts`, else "Drafts", "Utkast", "INBOX.Drafts").
   Without one the answer is 409 `imap_drafts_folder_required` with the folders a draft
   may go to (decoded from IMAP modified UTF-7; never the inbox, Sent, Trash, Junk or an
   outbox, crm.mail.imap.folders) so the member chooses; the form is sent again with it.
   The test holds the mailbox's lock when the mailbox is already known (a reconnect), so
   it never runs beside its poll.
2. Only then, in one transaction: the mailbox (`provider = 'imap'`, host, port and user
   name in plain columns), the password encrypted with the keyring (#108), the link to
   this organization and the audit row `mail_account.connected`.

The password is never logged, never stored in plain text and never returned: the card
has no field for it. A failed sign-in later (the poll, a draft) sets `needs_reauth` with
`auth_failed_at`, and the banner says "IMAP-inloggningen misslyckades - uppdatera
lösenordet"; `update_password` tests the new one before storing it (audit
`mail_account.password_updated`). Disconnecting and the removal of a member are
crm.mail.disconnect_service and crm.mail.offboarding, shared with Outlook.
"""

import re
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

import idna

from crm.audit.service import log_audit_as
from crm.core import clock
from crm.core.config import Settings
from crm.core.db import Database
from crm.core.errors import ApiError
from crm.core.logging import request_id_var
from crm.core.text import is_email_address, normalize_email
from crm.mail.connect_service import _ensure_link, _is_active_member
from crm.mail.imap import repo
from crm.mail.imap.client import Folder, ImapAccount, ImapError
from crm.mail.imap.folders import by_name, draft_choices, fit_for_drafts, pick_drafts, pick_sent
from crm.mail.imap.lock import MailboxBusy, session_lock
from crm.mail.providers.imap import ImapMailbox, ImapProvider
from crm.mail.repo import credentials
from crm.security.keyring import Keyring, KeyringError, keyring_from_settings
from crm.tenant.tx import Connection, set_context

# ImapError.code -> the API's error code (the UI's Swedish message, R5).
CONNECT_ERRORS = {
    "auth_failed": "imap_auth_failed",
    "unreachable": "imap_unreachable",
    "timeout": "imap_unreachable",
    "tls_failed": "imap_tls_failed",
    "unresolvable": "imap_host_not_found",
    "private_address": "imap_host_not_allowed",
    "protocol": "imap_protocol",
    "folder_missing": "imap_protocol",
}
# status_reason of a mailbox whose server refused the stored password.
AUTH_FAILED = "imap_auth_failed"
_HOST = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*$"
)
PASSWORD_LIMIT = 1000
USERNAME_LIMIT = 320


@dataclass(frozen=True)
class ConnectRequest:
    email_address: str
    host: str
    port: int
    username: str
    password: str = field(repr=False)
    drafts_folder: str | None = None


def _invalid(name: str, reason: str = "invalid") -> ApiError:
    return ApiError(422, "invalid_field", details={"field": name, "reason": reason})


def normalize_host(value: str) -> str:
    """A host name (IDN to ASCII) or an IP address; never a URL."""
    host = value.strip().rstrip(".").lower()
    if not host or len(host) > 253 or any(c in host for c in "/:@ ?#[]"):
        raise _invalid("host")
    try:
        ascii_host = idna.encode(host, uts46=True).decode("ascii")
    except idna.IDNAError:
        raise _invalid("host") from None
    if not _HOST.match(ascii_host):
        raise _invalid("host")
    return ascii_host


def _validated(request: ConnectRequest) -> ConnectRequest:
    address = normalize_email(request.email_address)
    if not is_email_address(address):
        raise _invalid("email_address")
    if not 1 <= request.port <= 65535:
        raise _invalid("port")
    username = request.username.strip()
    if not username or len(username) > USERNAME_LIMIT:
        raise _invalid("username", "required" if not username else "too_long")
    if not request.password or len(request.password) > PASSWORD_LIMIT:
        raise _invalid("password", "required" if not request.password else "too_long")
    return ConnectRequest(
        email_address=address,
        host=normalize_host(request.host),
        port=request.port,
        username=username,
        password=request.password,
        drafts_folder=(request.drafts_folder or "").strip() or None,
    )


def connect_error(error: ImapError, port: int) -> ApiError:
    code = CONNECT_ERRORS.get(error.code, "imap_protocol")
    details = {"port": port} if code == "imap_unreachable" else None
    return ApiError(422, code, details=details)


def _keyring(settings: Settings) -> Keyring:
    try:
        return keyring_from_settings(settings)
    except KeyringError:
        raise ApiError(503, "not_configured") from None


async def _folders(
    settings: Settings, login: ImapAccount, account_id: UUID | None = None
) -> list[Folder]:
    """The connection test. With the mailbox's id (a mailbox the CRM already polls) under
    its lock: 409 `mailbox_busy` if a poll holds it for too long."""
    provider = ImapProvider(settings)
    try:
        if account_id is None:
            return await provider.list_folders(login)
        async with session_lock(settings, account_id):
            return await provider.list_folders(login)
    except MailboxBusy:
        raise ApiError(409, "mailbox_busy", headers={"Retry-After": "15"}) from None
    except ImapError as error:
        raise connect_error(error, login.port) from None


def _choose(folders: list[Folder], wanted: str | None) -> tuple[str, str | None]:
    """(drafts folder, sent folder) by their decoded names."""
    if wanted is not None:
        drafts = by_name(folders, wanted)
        if drafts is None or not fit_for_drafts(drafts):
            raise _invalid("drafts_folder")
    else:
        drafts = pick_drafts(folders)
        if drafts is None:
            raise ApiError(
                409,
                "imap_drafts_folder_required",
                details={"folders": [f.name for f in draft_choices(folders)]},
            )
    sent = pick_sent(folders)
    return drafts.name, sent.name if sent else None


async def _audit(
    conn: Connection, org_id: UUID, user_id: UUID, action: str, account: dict[str, Any]
) -> None:
    await log_audit_as(
        conn,
        organization_id=org_id,
        actor_user_id=user_id,
        actor_type="user",
        request_id=request_id_var.get(),
        action=action,
        target=("mail_account", account["id"]),
        metadata={
            "email_address": account["email_address"],
            "provider": "imap",
            "host": account["imap_host"],
        },
    )


async def _user_tx_context(conn: Connection, org_id: UUID, user_id: UUID) -> None:
    await set_context(
        conn,
        org_id=org_id,
        user_id=user_id,
        actor_type="user",
        source="ui",
        request_id=request_id_var.get(),
    )


async def connect_mailbox(
    db: Database, settings: Settings, *, user_id: UUID, org_id: UUID, request: ConnectRequest
) -> dict[str, Any]:
    """Test, then store and link (see the module docstring). Returns the IMAP card."""
    request = _validated(request)
    keyring = _keyring(settings)
    login = ImapAccount(request.host, request.port, request.username, request.password)
    async with db.transaction() as conn:
        await _user_tx_context(conn, org_id, user_id)
        known = await repo.get_account(conn, user_id)
    drafts, sent = _choose(
        await _folders(settings, login, known["id"] if known else None), request.drafts_folder
    )
    async with db.transaction() as conn:
        await _user_tx_context(conn, org_id, user_id)
        if not await _is_active_member(conn, org_id, user_id):
            raise ApiError(403, "not_an_active_member")
        account, _created = await repo.save_account(
            conn,
            user_id,
            email_address=request.email_address,
            host=request.host,
            port=request.port,
            username=request.username,
            drafts_folder=drafts,
            sent_folder=sent,
        )
        await credentials.store_password(conn, keyring, user_id, account["id"], request.password)
        await repo.reset_sync_states(conn, user_id, account["id"])
        await _ensure_link(conn, org_id, user_id, account["id"])
        await _audit(conn, org_id, user_id, "mail_account.connected", account)
        return await card(conn, user_id, org_id)


async def update_password(
    db: Database, settings: Settings, *, user_id: UUID, org_id: UUID, password: str
) -> dict[str, Any]:
    """ "Uppdatera lösenord": the new password is tested (LOGIN) before it is stored; the
    mailbox is active again and the banner goes."""
    if not password or len(password) > PASSWORD_LIMIT:
        raise _invalid("password", "required" if not password else "too_long")
    keyring = _keyring(settings)
    async with db.transaction() as conn:
        await _user_tx_context(conn, org_id, user_id)
        account = await repo.get_account(conn, user_id)
    if account is None:
        raise ApiError(404, "not_found")
    login = ImapAccount(
        account["imap_host"], account["imap_port"], account["imap_username"], password
    )
    await _folders(settings, login, account["id"])
    async with db.transaction() as conn:
        await _user_tx_context(conn, org_id, user_id)
        await credentials.store_password(conn, keyring, user_id, account["id"], password)
        await conn.execute(
            "update mail_accounts set status = 'active', status_reason = null,"
            " auth_failed_at = null where id = %s and user_id = %s and deleted_at is null",
            (account["id"], user_id),
        )
        await _audit(conn, org_id, user_id, "mail_account.password_updated", account)
        return await card(conn, user_id, org_id)


async def link_here(conn: Connection, user_id: UUID, org_id: UUID) -> dict[str, Any]:
    """ "Använd i {organisation}": the IMAP mailbox connected elsewhere, linked here too."""
    account = await repo.get_account(conn, user_id)
    if account is None:
        raise ApiError(404, "not_found")
    if await _ensure_link(conn, org_id, user_id, account["id"]):
        await log_audit_as(
            conn,
            organization_id=org_id,
            actor_user_id=user_id,
            actor_type="user",
            request_id=request_id_var.get(),
            action="mail_account.linked",
            target=("mail_account", account["id"]),
            metadata={"email_address": account["email_address"], "provider": "imap"},
        )
    return await card(conn, user_id, org_id)


NOT_CONNECTED: dict[str, Any] = {
    "state": "not_connected",
    "linked_here": False,
    "link_id": None,
    "needs_reauth": False,
    "sync_enabled": False,
    "account": None,
    "sync": None,
}


def _iso(value: Any) -> str | None:
    return value.isoformat() if value else None


async def card(conn: Connection, user_id: UUID, org_id: UUID) -> dict[str, Any]:
    """The "Anslut via IMAP" card for this user here. Never the password."""
    account = await repo.get_account(conn, user_id)
    if account is None:
        return dict(NOT_CONNECTED)
    cur = await conn.execute(
        "select id, sync_enabled from mail_account_org_links where organization_id = %s"
        " and mail_account_id = %s and deleted_at is null",
        (org_id, account["id"]),
    )
    link = await cur.fetchone()
    if account["status"] in ("needs_reauth", "disconnected"):
        state = account["status"]
    else:
        state = "connected" if link else "connected_elsewhere"
    states = await repo.sync_states(conn, user_id, account["id"])
    failing = [s for s in states if s["status"] == "failing"]
    sync_status = "failing" if failing else ("ok" if account["last_synced_at"] else "pending")
    return {
        "state": state,
        "linked_here": link is not None,
        "link_id": str(link["id"]) if link else None,
        "needs_reauth": account["status"] == "needs_reauth",
        "sync_enabled": bool(link["sync_enabled"]) if link else False,
        "account": {
            "id": str(account["id"]),
            "provider": "imap",
            "email_address": account["email_address"],
            "host": account["imap_host"],
            "port": account["imap_port"],
            "username": account["imap_username"],
            "drafts_folder": account["imap_drafts_folder"],
            "sent_folder": account["imap_sent_folder"],
            "status": account["status"],
            "status_reason": account["status_reason"],
            "auth_failed_at": _iso(account["auth_failed_at"]),
            "last_synced_at": _iso(account["last_synced_at"]),
        },
        "sync": {
            # pending: not polled successfully yet ("Har du skickat mejlet?" until then).
            "status": sync_status,
            "last_error": failing[0]["last_error"] if failing else None,
            "retry_after": _iso(
                min((s["retry_after"] for s in failing if s["retry_after"]), default=None)
            ),
        },
    }


async def load_mailbox(
    conn: Connection, keyring: Keyring, user_id: UUID, account_id: UUID
) -> tuple[dict[str, Any], ImapMailbox]:
    """The account row and its login, password decrypted (server code only). 404 when the
    mailbox or its password is gone; KeyringError when the keys do not fit."""
    account = await repo.get_by_id(conn, user_id, account_id)
    if account is None:
        raise ApiError(404, "not_found")
    password = await credentials.read_password(conn, keyring, user_id, account_id)
    login = ImapAccount(
        account["imap_host"], account["imap_port"], account["imap_username"], password
    )
    mailbox = ImapMailbox(
        login=login,
        email_address=account["email_address"],
        display_name=account["display_name"],
        drafts_folder=account["imap_drafts_folder"] or "Drafts",
    )
    return account, mailbox


async def mark_auth_failed(conn: Connection, user_id: UUID, account_id: UUID) -> None:
    """The server refused the stored password: `needs_reauth` and the banner. The status
    trigger records it in every linked organization's history."""
    await conn.execute(
        "update mail_accounts set status = 'needs_reauth', status_reason = %s,"
        " auth_failed_at = %s where id = %s and user_id = %s and status = 'active'",
        (AUTH_FAILED, clock.now(), account_id, user_id),
    )
