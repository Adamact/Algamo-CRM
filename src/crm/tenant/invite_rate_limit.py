"""Rate limit for the public invitation and password reset endpoints (#25): at most 10
attempts per client IP in 10 minutes, counted in Redis (`INCR` + `EXPIRE`).

Keys are `<namespace>:<bucket>:<hmac(ip)>` (namespace `crm:ratelimit`); the IP is stored
only as a keyed hash. A Redis outage lets requests through (logged) rather than locking
everyone out of joining. #109 may replace this with the shared limiter.
"""

import hashlib
import hmac
import logging
from typing import Annotated

from fastapi import Depends, Request
from redis.asyncio import Redis
from redis.exceptions import RedisError

from crm.auth.deps import get_settings_dep
from crm.core.config import Settings
from crm.core.errors import ApiError

logger = logging.getLogger("crm.ratelimit")

LIMIT = 10
WINDOW_SECONDS = 600
NAMESPACE = "crm:ratelimit"


def _redis(request: Request, settings: Settings) -> Redis:
    client: Redis | None = getattr(request.app.state, "rate_limit_redis", None)
    if client is None:
        client = Redis.from_url(settings.redis_url.get_secret_value())
        request.app.state.rate_limit_redis = client
    return client


def _key(request: Request, settings: Settings, bucket: str) -> str:
    namespace = getattr(request.app.state, "rate_limit_namespace", NAMESPACE)
    ip = request.client.host if request.client else "unknown"
    digest = hmac.new(
        settings.session_secret.get_secret_value().encode(), ip.encode(), hashlib.sha256
    ).hexdigest()[:32]
    return f"{namespace}:{bucket}:{digest}"


async def check_rate_limit(request: Request, settings: Settings, bucket: str) -> None:
    """Count this attempt; 429 `rate_limited` from the 11th within the window."""
    key = _key(request, settings, bucket)
    try:
        redis = _redis(request, settings)
        count = await redis.incr(key)
        if count == 1:
            await redis.expire(key, WINDOW_SECONDS)
    except (RedisError, OSError):
        logger.warning("rate limiter unavailable; request allowed", extra={"bucket": bucket})
        return
    if count > LIMIT:
        raise ApiError(429, "rate_limited", headers={"Retry-After": str(WINDOW_SECONDS)})


def rate_limited(bucket: str):  # type: ignore[no-untyped-def]
    """FastAPI dependency: `dependencies=[Depends(rate_limited("invite"))]`."""

    async def dependency(
        request: Request, settings: Annotated[Settings, Depends(get_settings_dep)]
    ) -> None:
        await check_rate_limit(request, settings, bucket)

    return dependency
