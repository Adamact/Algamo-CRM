"""Signed, single-use OAuth state with PKCE (#7). Reused by the mail epic (`connect_mailbox`).

Starting a flow creates:

- a random `nonce` (also the OpenID Connect nonce in the ID token),
- a PKCE pair (S256),
- a row in `oauth_states` keyed by SHA-256(nonce), holding the verifier and `return_to`,
  expiring after 10 minutes,
- the `state` parameter: `{n: nonce, p: purpose, r: return_to, iat}` as base64url JSON plus
  an HMAC-SHA256 signature with SESSION_SECRET,
- the short-lived httponly cookie `crm_oauth` holding the nonce, which binds the flow to the
  browser that started it (login CSRF protection).

The callback verifies the signature, checks the cookie, and marks the row used; expired,
used, unknown or tampered states raise `StateInvalid`.
"""

import base64
import binascii
import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass
from datetime import timedelta
from typing import Literal
from uuid import UUID

from fastapi import Response

from crm.auth.sessions import Connection, uses_secure_cookie
from crm.core import clock
from crm.core.config import Settings

# `invite`: "Gå med med Microsoft" on an invitation (#25). `connect_fortnox`: "Anslut
# Fortnox" (#129). `google_sign_in`: "Logga in med Google" (#124), its own purpose so a
# Google state is never accepted by the Microsoft callback or the other way round.
# `connect_gmail`: "Anslut Gmail" (#125), the metadata-only mailbox connection.
Purpose = Literal[
    "sign_in", "connect_mailbox", "invite", "connect_fortnox", "google_sign_in", "connect_gmail"
]
PURPOSES: tuple[Purpose, ...] = (
    "sign_in",
    "connect_mailbox",
    "invite",
    "connect_fortnox",
    "google_sign_in",
    "connect_gmail",
)

STATE_LIFETIME = timedelta(minutes=10)
COOKIE_NAME = "crm_oauth"
COOKIE_PATH = "/api/auth/microsoft"
GOOGLE_COOKIE_PATH = "/api/auth/google"
MAX_RETURN_TO = 2000
MAX_STATE_LENGTH = 4096


class StateInvalid(Exception):
    """The OAuth state cannot be used. `reason` is for logs only, never shown."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class StartedFlow:
    state: str
    nonce: str
    code_challenge: str


@dataclass(frozen=True)
class ConsumedState:
    purpose: Purpose
    nonce: str
    code_verifier: str
    return_to: str
    # Purpose `invite`: the invitation being accepted (#25).
    invitation_id: UUID | None = None
    # Extra signed fields of the flow, e.g. the user and organization of a mailbox
    # connection (#69); covered by the HMAC like the rest of the state.
    extra: dict[str, object] | None = None


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _key(settings: Settings) -> bytes:
    # Domain-separated from the other uses of SESSION_SECRET (throttle hashes).
    secret = settings.session_secret.get_secret_value().encode()
    return hmac.new(secret, b"crm:oauth-state:v1", hashlib.sha256).digest()


def hash_nonce(nonce: str) -> bytes:
    return hashlib.sha256(nonce.encode("ascii", errors="replace")).digest()


def pkce_pair() -> tuple[str, str]:
    """(code_verifier, code_challenge) for PKCE with S256 (RFC 7636)."""
    verifier = secrets.token_urlsafe(64)
    challenge = _b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
    return verifier, challenge


def safe_return_to(value: str | None) -> str:
    """A same-origin relative path, else `/`. Mirrors safeReturnTo in the frontend."""
    if not value or not value.startswith("/") or value.startswith("//"):
        return "/"
    if len(value) > MAX_RETURN_TO:
        return "/"
    if any(ch == "\\" or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        return "/"
    if value == "/login" or value.startswith("/login?"):
        return "/"
    return value


def encode_state(settings: Settings, payload: dict[str, object]) -> str:
    body = _b64encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode())
    signature = hmac.new(_key(settings), body.encode("ascii"), hashlib.sha256).digest()
    return f"{body}.{_b64encode(signature)}"


def decode_state(settings: Settings, state: str) -> dict[str, object]:
    """The verified payload, or StateInvalid("signature"/"malformed")."""
    if len(state) > MAX_STATE_LENGTH or state.count(".") != 1:
        raise StateInvalid("malformed")
    body, signature = state.split(".")
    expected = hmac.new(_key(settings), body.encode("ascii", "replace"), hashlib.sha256).digest()
    # Compare the canonical encodings, not the decoded bytes: the last base64url character
    # of a 32-byte MAC carries two padding bits that a decoder ignores, so another
    # character could otherwise decode to the same MAC.
    if not hmac.compare_digest(_b64encode(expected).encode(), signature.encode("ascii", "replace")):
        raise StateInvalid("signature")
    try:
        payload = json.loads(_b64decode(body))
    except (binascii.Error, ValueError):
        raise StateInvalid("malformed") from None
    if not isinstance(payload, dict) or not isinstance(payload.get("n"), str):
        raise StateInvalid("malformed")
    return payload


async def start_flow(
    conn: Connection,
    settings: Settings,
    purpose: Purpose,
    return_to: str,
    *,
    invitation_id: UUID | None = None,
    extra: dict[str, str] | None = None,
) -> StartedFlow:
    """Create the state row; the PKCE verifier stays in the database until the callback."""
    nonce = secrets.token_urlsafe(32)
    verifier, challenge = pkce_pair()
    now = clock.now()
    return_to = safe_return_to(return_to)
    await conn.execute(
        """
        insert into oauth_states
            (nonce_hash, purpose, code_verifier, return_to, created_at, expires_at,
             invitation_id)
        values (%s, %s, %s, %s, %s, %s, %s)
        """,
        (
            hash_nonce(nonce),
            purpose,
            verifier,
            return_to,
            now,
            now + STATE_LIFETIME,
            invitation_id,
        ),
    )
    payload: dict[str, object] = {
        "n": nonce,
        "p": purpose,
        "r": return_to,
        "iat": int(now.timestamp()),
    }
    if extra:
        payload["x"] = dict(extra)
    state = encode_state(settings, payload)
    return StartedFlow(state=state, nonce=nonce, code_challenge=challenge)


async def consume_state(
    conn: Connection,
    settings: Settings,
    state: str,
    cookie_nonce: str | None,
    purpose: Purpose,
) -> ConsumedState:
    """Verify and mark the state used (single-use). Raises StateInvalid."""
    payload = decode_state(settings, state)
    nonce = str(payload["n"])
    if not cookie_nonce or not hmac.compare_digest(cookie_nonce.encode(), nonce.encode()):
        raise StateInvalid("cookie")
    if payload.get("p") != purpose:
        raise StateInvalid("purpose")
    cur = await conn.execute(
        """
        select id, purpose, code_verifier, return_to, expires_at, used_at, invitation_id
        from oauth_states where nonce_hash = %s
        for update
        """,
        (hash_nonce(nonce),),
    )
    row = await cur.fetchone()
    if row is None:
        raise StateInvalid("unknown")
    if row["used_at"] is not None:
        raise StateInvalid("replayed")
    now = clock.now()
    if row["expires_at"] <= now:
        raise StateInvalid("expired")
    if row["purpose"] != purpose:
        raise StateInvalid("purpose")
    await conn.execute("update oauth_states set used_at = %s where id = %s", (now, row["id"]))
    return ConsumedState(
        purpose=purpose,
        nonce=nonce,
        code_verifier=row["code_verifier"],
        return_to=safe_return_to(row["return_to"]),
        invitation_id=row["invitation_id"],
        extra=payload["x"] if isinstance(payload.get("x"), dict) else None,
    )


def set_flow_cookie(
    response: Response, settings: Settings, nonce: str, path: str = COOKIE_PATH
) -> None:
    # SameSite=Lax: the callback is a top-level GET navigation from Microsoft, which Lax
    # cookies accompany; a cross-site POST or subrequest never carries it.
    response.set_cookie(
        COOKIE_NAME,
        nonce,
        max_age=int(STATE_LIFETIME.total_seconds()),
        path=path,
        secure=uses_secure_cookie(settings),
        httponly=True,
        samesite="lax",
    )


def clear_flow_cookie(response: Response, settings: Settings, path: str = COOKIE_PATH) -> None:
    response.delete_cookie(
        COOKIE_NAME,
        path=path,
        secure=uses_secure_cookie(settings),
        httponly=True,
        samesite="lax",
    )
