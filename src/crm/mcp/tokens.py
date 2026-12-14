"""Codes and tokens of the Claude connector (#391): random strings with a readable prefix
(so a leaked one is recognizable in a secret scan); only their SHA-256 is stored."""

import hashlib
import secrets
from datetime import timedelta
from typing import Literal

Kind = Literal["request", "code", "access", "refresh"]

# The consent page's link, the authorization code, the access token and the refresh token.
PREFIXES: dict[Kind, str] = {
    "request": "mcpreq_",
    "code": "mcpcode_",
    "access": "mcpat_",
    "refresh": "mcprt_",
}

REQUEST_TTL = timedelta(minutes=10)
CODE_TTL = timedelta(seconds=60)
ACCESS_TTL = timedelta(hours=1)
# Idle lifetime: every refresh issues a new refresh token valid this long.
REFRESH_TTL = timedelta(days=30)

# The only scope: read what the member can read in the organization.
SCOPE = "crm.read"
SCOPES = [SCOPE]


def new_token(kind: Kind) -> str:
    return PREFIXES[kind] + secrets.token_urlsafe(32)


def token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()
