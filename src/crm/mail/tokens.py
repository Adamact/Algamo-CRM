"""A valid OAuth access token for a mailbox, refreshed once even under concurrency (#70):
Microsoft, and Gmail metadata (#125, crm.mail.google.sync passes a `TokenRefresher`).

    token = await get_valid_access_token(db, settings, provider, user_id, mail_account_id)

Access tokens last about an hour; refresh tokens rotate on every use. A token with more
than five minutes left is returned as it is. Otherwise one caller refreshes it: the
credentials row is locked (`FOR UPDATE`), the expiry is checked again (another worker or
the API may just have refreshed it), and the new access and refresh tokens replace the old
ones in the same transaction. The row lock makes this safe across the API and the arq
worker processes.

When Microsoft says the user has to sign in again (expired or revoked refresh token,
changed password, MFA, consent removed), the mailbox gets `needs_reauth` with a reason, as
the system actor ("E-postsynk"), so the history shows it, sync pauses and the owner sees
the banner. Nothing is deleted. A response with a send scope is refused (R1): the mailbox
gets `needs_reauth` / `forbidden_scope` and nothing is stored. Network errors and 5xx are
retried with backoff; the status does not change.

A mailbox whose tokens are not there at all (`credentials_missing`: a seeded demo mailbox,
a database restored without the credentials table) needs a new sign-in too. It used to
answer 404, as if the mailbox were someone else's: the draft stayed `pending` and the sync
job crashed on every tick.
"""

import asyncio
import logging
from datetime import timedelta
from typing import Protocol
from uuid import UUID

from crm.core import clock
from crm.core.config import Settings
from crm.core.db import Database
from crm.core.errors import ApiError
from crm.mail.graph.provider import MailConnectError
from crm.mail.provider import ProviderTokenSet
from crm.mail.repo import accounts, credentials
from crm.mail.repo.accounts import mail_sync_tx
from crm.security.keyring import KeyringError, keyring_from_settings
from crm.tenant.tx import Source

logger = logging.getLogger("crm.mail")

FRESH_FOR = timedelta(minutes=5)
# Waits between the three tries of a refresh that failed on the network or with a 5xx.
BACKOFF_SECONDS: tuple[float, ...] = (0.5, 2.0)
REAUTH_REASONS = frozenset(
    {"invalid_grant", "interaction_required", "consent_revoked", "send_scope", "missing_scope"}
)
# status_reason of an active mailbox that has no stored tokens.
CREDENTIALS_MISSING = "credentials_missing"


class TokenRefresher(Protocol):
    """What a refresh needs: every MailProvider, and Gmail's metadata client (#125)."""

    async def refresh(self, refresh_token: str) -> ProviderTokenSet: ...


class MailReauthRequired(Exception):
    """The owner must sign in again ("Anslut igen"); `reason` is the stored status_reason."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class MailTokenUnavailable(Exception):
    """A temporary failure (network, Microsoft 5xx); try again later. Status unchanged."""


def _status_reason(code: str) -> str:
    return "forbidden_scope" if code == "send_scope" else code


async def _refresh_with_backoff(provider: TokenRefresher, refresh_token: str) -> ProviderTokenSet:
    attempts = len(BACKOFF_SECONDS) + 1
    for attempt in range(attempts):
        try:
            return await provider.refresh(refresh_token)
        except MailConnectError as error:
            if error.code != "transient" or attempt == attempts - 1:
                raise
        await asyncio.sleep(BACKOFF_SECONDS[attempt])
    raise AssertionError("unreachable")  # pragma: no cover


async def get_valid_access_token(
    db: Database,
    settings: Settings,
    provider: TokenRefresher,
    user_id: UUID,
    mail_account_id: UUID,
    *,
    force_refresh: bool = False,
    source: Source = "email-sync",
) -> str:
    """The decrypted access token (server code only: never a response, log or report).
    `force_refresh` after Graph answered 401 to a token that looked valid (#76). `source`
    names the actor of a status change in the history: the Gmail sync (#125) passes
    `gmail_sync` ("Gmail-synk").

    No TOKEN_ENCRYPTION_KEYS, or a key rotated away, is the server's problem, not the
    owner's: MailTokenUnavailable, like an outage, so callers answer 503 and the sync job
    stops for this run instead of failing and retrying."""
    try:
        return await _access_token(
            db, settings, provider, user_id, mail_account_id, force_refresh, source
        )
    except KeyringError:
        logger.error("mail tokens cannot be decrypted: check TOKEN_ENCRYPTION_KEYS")
        raise MailTokenUnavailable() from None


async def _access_token(
    db: Database,
    settings: Settings,
    provider: TokenRefresher,
    user_id: UUID,
    mail_account_id: UUID,
    force_refresh: bool,
    source: Source,
) -> str:
    keyring = keyring_from_settings(settings)
    failure: str | None = None
    seen_access_token: str | None = None
    async with mail_sync_tx(db, user_id, source) as conn:
        account = await accounts.get_account(conn, user_id, mail_account_id)
        if account["status"] != "active":
            raise MailReauthRequired(account["status_reason"] or account["status"])
        try:
            stored = await credentials.read_tokens(conn, keyring, user_id, mail_account_id)
        except ApiError as error:
            if error.code != "not_found":
                raise
            # The mailbox is the caller's own (get_account above); only its tokens are
            # gone. Committed with this transaction, before the raise below.
            failure = CREDENTIALS_MISSING
            await accounts.set_status(conn, user_id, mail_account_id, "needs_reauth", failure)
            logger.info("mail account needs re-authentication", extra={"reason": failure})
        else:
            if not force_refresh and stored.access_token_expires_at > clock.now() + FRESH_FOR:
                return stored.access_token
            seen_access_token = stored.access_token
    if failure:
        raise MailReauthRequired(failure)

    async with mail_sync_tx(db, user_id, source) as conn:
        # Single flight: the second caller waits here, then finds the fresh token.
        stored = await credentials.read_tokens(conn, keyring, user_id, mail_account_id, lock=True)
        fresh = stored.access_token_expires_at > clock.now() + FRESH_FOR
        # Forced: refresh unless another caller already replaced the token we saw.
        if fresh and (not force_refresh or stored.access_token != seen_access_token):
            return stored.access_token
        try:
            tokens = await _refresh_with_backoff(provider, stored.refresh_token)
        except MailConnectError as error:
            if error.code == "transient":
                logger.warning("mail token refresh failed temporarily")
                raise MailTokenUnavailable() from None
            if error.code not in REAUTH_REASONS:
                logger.warning("mail token refresh failed", extra={"reason": error.code})
                raise MailTokenUnavailable() from None
            failure = _status_reason(error.code)
            # Committed with this transaction, after the raise below is caught.
            await accounts.set_status(conn, user_id, mail_account_id, "needs_reauth", failure)
            logger.info("mail account needs re-authentication", extra={"reason": failure})
        else:
            await credentials.store_tokens(conn, keyring, user_id, mail_account_id, tokens)
            await accounts.set_granted_scopes(conn, user_id, mail_account_id, tokens.granted_scopes)
            return tokens.access_token
    raise MailReauthRequired(failure)
