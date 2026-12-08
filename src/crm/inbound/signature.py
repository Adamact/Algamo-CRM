"""The `X-Algamo-Signature` header of an inbound form request (#123).

    X-Algamo-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256(secret, "<t>." + raw body)>

The HMAC covers the raw bytes the website sent, so the handler verifies before it parses
JSON. A request is refused when its timestamp is more than `TOLERANCE_SECONDS` away from
the server's clock or when no valid secret (the current one, or the previous one during
the 24 hours after "Skapa ny hemlighet") gives the same signature. Comparisons are
constant-time. The caller answers every refusal alike, so a prober learns nothing.
"""

import hashlib
import hmac
from collections.abc import Iterable

HEADER = "X-Algamo-Signature"
TOLERANCE_SECONDS = 300
# A longer header is not ours: refuse before splitting it.
MAX_HEADER_CHARS = 1000


def sign(secret: str, timestamp: int, body: bytes) -> str:
    """The hex signature of `body` at `timestamp` (what the website computes)."""
    message = str(timestamp).encode("ascii") + b"." + body
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def header_value(secret: str, timestamp: int, body: bytes) -> str:
    """The whole header value, for tests and the documentation's examples."""
    return f"t={timestamp},v1={sign(secret, timestamp, body)}"


def parse(header: str | None) -> tuple[int, list[str]] | None:
    """`(timestamp, [v1 signatures])`, or None when the header is missing or malformed."""
    if not header or len(header) > MAX_HEADER_CHARS:
        return None
    timestamp: int | None = None
    signatures: list[str] = []
    for part in header.split(","):
        key, sep, value = part.strip().partition("=")
        if not sep:
            return None
        if key == "t":
            if not value.isascii() or not value.isdigit() or len(value) > 12:
                return None
            timestamp = int(value)
        elif key == "v1":
            signatures.append(value.lower())
    if timestamp is None or not signatures:
        return None
    return timestamp, signatures


def verify(header: str | None, body: bytes, secrets: Iterable[str], now: float) -> bool:
    """Whether `header` signs `body` with one of `secrets` within the time window."""
    parsed = parse(header)
    if parsed is None:
        return False
    timestamp, signatures = parsed
    if abs(now - timestamp) > TOLERANCE_SECONDS:
        return False
    found = False
    for secret in secrets:
        expected = sign(secret, timestamp, body)
        for candidate in signatures:
            # Every comparison runs: no early exit tells which secret or signature matched.
            found |= hmac.compare_digest(expected, candidate)
    return found
