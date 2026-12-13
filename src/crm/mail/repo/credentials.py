"""MailCredentialsRepo (#67): the only code that reads mail_account_credentials.

Tokens are encrypted with the shared keyring (#108), each bound to its row and column
(`mail_account_credentials:<mail_account_id>:<column>`), so a ciphertext copied elsewhere
cannot be decrypted. Decrypted tokens go to server code only: never to an API response, a
session, a log line, an error report or the audit log. A full disconnect hard-deletes the
row (crypto-shredding, #70). `crm secrets-reencrypt` rotates every column. An IMAP
mailbox (#126) keeps its password here instead of tokens (`password_enc`).
"""

from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from crm.core import clock
from crm.core.errors import ApiError
from crm.mail.provider import ProviderTokenSet
from crm.security.keyring import Keyring, register_encrypted_column
from crm.tenant.tx import Connection

TABLE = "mail_account_credentials"
ACCESS = register_encrypted_column(TABLE, "mail_account_id", "access_token_enc", scope="user")
REFRESH = register_encrypted_column(TABLE, "mail_account_id", "refresh_token_enc", scope="user")
# An IMAP mailbox's password or app password (#126); the token columns stay empty.
PASSWORD = register_encrypted_column(TABLE, "mail_account_id", "password_enc", scope="user")


@dataclass(frozen=True)
class StoredTokens:
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    access_token_expires_at: datetime
    refresh_token_rotated_at: datetime


async def _owns(conn: Connection, user_id: UUID, mail_account_id: UUID) -> bool:
    cur = await conn.execute(
        "select 1 from mail_accounts where id = %s and user_id = %s and deleted_at is null",
        (mail_account_id, user_id),
    )
    return await cur.fetchone() is not None


async def store_tokens(
    conn: Connection,
    keyring: Keyring,
    user_id: UUID,
    mail_account_id: UUID,
    tokens: ProviderTokenSet,
) -> None:
    """Save (or replace) the mailbox's tokens, encrypted with the newest key."""
    if not await _owns(conn, user_id, mail_account_id):
        raise ApiError(404, "not_found")
    now = clock.now()
    await conn.execute(
        """
        insert into mail_account_credentials
            (mail_account_id, user_id, access_token_enc, refresh_token_enc,
             access_token_expires_at, refresh_token_rotated_at)
        values (%s, %s, %s, %s, %s, %s)
        on conflict (mail_account_id) do update
            set access_token_enc = excluded.access_token_enc,
                refresh_token_enc = excluded.refresh_token_enc,
                access_token_expires_at = excluded.access_token_expires_at,
                refresh_token_rotated_at = excluded.refresh_token_rotated_at
        """,
        (
            mail_account_id,
            user_id,
            keyring.encrypt(tokens.access_token, ACCESS.bind(mail_account_id)),
            keyring.encrypt(tokens.refresh_token, REFRESH.bind(mail_account_id)),
            tokens.expires_at,
            now,
        ),
    )


async def read_tokens(
    conn: Connection,
    keyring: Keyring,
    user_id: UUID,
    mail_account_id: UUID,
    *,
    lock: bool = False,
) -> StoredTokens:
    """The decrypted tokens of the user's own mailbox; KeyringError if a value was
    tampered with or copied from another row or column. `lock=True` holds the row until
    the transaction ends (the single-flight refresh, #70)."""
    query = (
        "select c.access_token_enc, c.refresh_token_enc, c.access_token_expires_at,"
        " c.refresh_token_rotated_at"
        " from mail_account_credentials c join mail_accounts a on a.id = c.mail_account_id"
        " where c.mail_account_id = %s and c.user_id = %s and a.user_id = %s"
        " and a.deleted_at is null"
    )
    if lock:
        query += " for update of c"
    cur = await conn.execute(query, (mail_account_id, user_id, user_id))
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return StoredTokens(
        access_token=keyring.decrypt(row["access_token_enc"], ACCESS.bind(mail_account_id)),
        refresh_token=keyring.decrypt(row["refresh_token_enc"], REFRESH.bind(mail_account_id)),
        access_token_expires_at=row["access_token_expires_at"],
        refresh_token_rotated_at=row["refresh_token_rotated_at"],
    )


async def store_password(
    conn: Connection, keyring: Keyring, user_id: UUID, mail_account_id: UUID, password: str
) -> None:
    """Save (or replace) an IMAP mailbox's password (#126), encrypted with the newest key.
    Never logged, never returned to a client."""
    if not await _owns(conn, user_id, mail_account_id):
        raise ApiError(404, "not_found")
    await conn.execute(
        """
        insert into mail_account_credentials (mail_account_id, user_id, password_enc)
        values (%s, %s, %s)
        on conflict (mail_account_id) do update
            set password_enc = excluded.password_enc,
                access_token_enc = null,
                refresh_token_enc = null,
                access_token_expires_at = null,
                refresh_token_rotated_at = null
        """,
        (mail_account_id, user_id, keyring.encrypt(password, PASSWORD.bind(mail_account_id))),
    )


async def read_password(
    conn: Connection, keyring: Keyring, user_id: UUID, mail_account_id: UUID
) -> str:
    """The decrypted password of the user's own IMAP mailbox (server code only). 404 when
    there is none; KeyringError if the value was tampered with or copied."""
    cur = await conn.execute(
        "select c.password_enc from mail_account_credentials c"
        " join mail_accounts a on a.id = c.mail_account_id"
        " where c.mail_account_id = %s and c.user_id = %s and a.user_id = %s"
        " and a.deleted_at is null and c.password_enc is not null",
        (mail_account_id, user_id, user_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return keyring.decrypt(row["password_enc"], PASSWORD.bind(mail_account_id))


async def delete_tokens(conn: Connection, user_id: UUID, mail_account_id: UUID) -> bool:
    """Crypto-shredding on a full disconnect (#70): the tokens are gone for good."""
    cur = await conn.execute(
        "delete from mail_account_credentials where mail_account_id = %s and user_id = %s",
        (mail_account_id, user_id),
    )
    return cur.rowcount > 0
