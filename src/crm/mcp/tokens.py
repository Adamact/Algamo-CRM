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

# Read what the member can read in the organization; every connection has it.
READ_SCOPE = "crm.read"
# Create and change records as the member: only when the member allowed it on the consent
# page, an admin allows changes in the organization, and the member's role may write.
WRITE_SCOPE = "crm.write"
SCOPES = [READ_SCOPE, WRITE_SCOPE]
# What the MCP endpoint needs on every request; write tools check WRITE_SCOPE themselves.
REQUIRED_SCOPES = [READ_SCOPE]


def grantable(requested: list[str] | None) -> list[str]:
    """The scopes an authorization request may lead to: the known ones it names, always
    with read (a client that asks for nothing, or only for write, still gets read)."""
    wanted = set(requested or SCOPES) & set(SCOPES)
    return [scope for scope in SCOPES if scope in wanted | {READ_SCOPE}]


def new_token(kind: Kind) -> str:
    return PREFIXES[kind] + secrets.token_urlsafe(32)


def token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()
