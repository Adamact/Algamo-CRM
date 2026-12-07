"""Undo tokens for follow-up actions (#91). The compensating change of an action (the
`UndoPlan` of crm.follow_ups.actions) is kept in Redis for a few seconds under a random
token, bound to the organization and the member who acted:

    crm:undo:{token}  ->  {"org_id", "user_id", "plan"}

The client only ever holds the token: it never sends the previous state back. A token is
single use (read and deleted in one step), and expires by itself. The toast shows
**Ångra** for 10 seconds; the key lives a little longer, so a click at the last moment
still arrives in time. Without Redis an action still succeeds, just without an undo.
"""

import json
import logging
import secrets
from typing import Any
from uuid import UUID

from fastapi import Request
from redis.asyncio import Redis
from redis.exceptions import RedisError

logger = logging.getLogger("crm.follow_ups")

KEY_PREFIX = "crm:undo"
# What the toast promises, and how long the key really lives.
UNDO_SECONDS = 10
TTL_SECONDS = 15


class UndoStore:
    def __init__(self, redis_url: str) -> None:
        self._url = redis_url
        self._redis: Redis | None = None
        # Tests give each run its own keys.
        self.namespace = KEY_PREFIX

    def _client(self) -> Redis:
        if self._redis is None:
            self._redis = Redis.from_url(
                self._url, socket_connect_timeout=1, socket_timeout=1, decode_responses=True
            )
        return self._redis

    def _key(self, token: str) -> str:
        return f"{self.namespace}:{token}"

    async def put(self, org_id: UUID, user_id: UUID, plan: dict[str, Any]) -> str | None:
        """Keep the plan; the token, or None when Redis is not reachable."""
        token = secrets.token_urlsafe(24)
        value = json.dumps({"org_id": str(org_id), "user_id": str(user_id), "plan": plan})
        try:
            await self._client().set(self._key(token), value, ex=TTL_SECONDS)
        except (RedisError, OSError):
            logger.warning("undo_unavailable")
            return None
        return token

    async def take(self, token: str, org_id: UUID, user_id: UUID) -> dict[str, Any] | None:
        """The plan behind the token, once: None when it expired, was used, or belongs to
        another organization or member."""
        try:
            value = await self._client().getdel(self._key(token))
        except (RedisError, OSError):
            logger.warning("undo_unavailable")
            return None
        if value is None:
            return None
        try:
            stored = json.loads(value)
        except ValueError:
            return None
        if stored.get("org_id") != str(org_id) or stored.get("user_id") != str(user_id):
            return None
        plan = stored.get("plan")
        return plan if isinstance(plan, dict) else None

    async def aclose(self) -> None:
        if self._redis is not None:
            await self._redis.aclose()
            self._redis = None


def get_undo_store(request: Request) -> UndoStore:
    """One store per app (crm.api.follow_up_actions uses it as a dependency)."""
    state = request.app.state
    store: UndoStore | None = getattr(state, "undo_store", None)
    if store is None:
        store = state.undo_store = UndoStore(state.settings.redis_url.get_secret_value())
    return store
