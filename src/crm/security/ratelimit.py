"""Rate limits for expensive and sensitive endpoints (#109). The bucket table and the
endpoint checklist are in docs/security/rate-limits.md.

- **Fixed window in Redis:** `INCR` + `EXPIRE` in one MULTI transaction, so 50 parallel
  requests against a limit of 10 let exactly 10 through. Keys are
  `crm:rl:<bucket>:<scope>:<id>:<window start>` and expire on their own. `<id>` is a
  user or organization id, or for IPs an HMAC (SESSION_SECRET) of the /24 or /48 prefix:
  never a plain IP address or email.
- **Per user, per org, per IP prefix or per API key.** Members behind one office NAT are
  counted per user and org, so the per-IP buckets (public endpoints) are generous. The
  public REST API (#135) counts per API key.
- **Defaults in code** (`DEFAULTS`), overridable per bucket with the `RATE_LIMITS` setting
  (JSON, e.g. `{"export": {"limit": 20, "window_seconds": 3600}}`).
- **Redis down: fail open.** The request goes through and `ratelimit_unavailable` is
  logged; the limiter then skips Redis for a few seconds instead of waiting on every
  request.
- A refused request gets 429 `rate_limited` with `Retry-After` and `retry_after`. Each hit
  is logged with bucket and ids only; the third export-type hit by one user within an
  hour writes `security.export_rate_limited` to the audit log.

Usage on an endpoint: `dependencies=[Depends(rate_limit("export"))]`. Every
authenticated `/api` request also counts against `api_default` (crm.api).
"""

import hashlib
import hmac
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from fastapi import Depends, Request
from redis.asyncio import Redis
from redis.exceptions import RedisError

from crm.audit.ip import truncate_ip
from crm.auth.deps import CurrentUser, get_settings_dep, require_user
from crm.core.config import Settings
from crm.core.errors import ApiError

logger = logging.getLogger("crm.ratelimit")

Per = Literal["user", "org", "ip", "api_key", "endpoint"]
KEY_PREFIX = "crm:rl"
# After a Redis error the limiter lets requests through without asking Redis this long.
OUTAGE_BACKOFF_SECONDS = 5.0


@dataclass(frozen=True)
class Limit:
    limit: int
    window_seconds: int
    per: Per


DEFAULTS: dict[str, Limit] = {
    # Exports (IMP), GDPR (#115, #116), imports, drafts (MAIL): see the checklist.
    "export": Limit(10, 3600, "user"),
    "org_export": Limit(3, 86_400, "org"),
    "gdpr_export": Limit(10, 3600, "user"),
    "gdpr_erasure": Limit(20, 3600, "org"),
    # "Is this address on the marketing suppression list?" (#138): admins only, and few, so
    # the check cannot be used to test a list of addresses.
    "newsletter_suppression_check": Limit(30, 3600, "user"),
    "import": Limit(20, 3600, "org"),
    "draft_create": Limit(30, 60, "user"),
    # "Anslut via IMAP" and a new password (#126): each one logs in to an outside server,
    # so the CRM can never be used to try passwords against a mailbox.
    "imap_connect": Limit(10, 900, "user"),
    # The quote's PDF (#122): up to 10 MB each, written encrypted to the server's disk.
    "attachment_upload": Limit(60, 3600, "user"),
    "invite_create": Limit(30, 3600, "org"),
    # Public: per IP prefix.
    "invite_accept": Limit(10, 600, "ip"),
    "password_reset": Limit(10, 600, "ip"),
    "public_default": Limit(60, 60, "ip"),
    # Unauthenticated auth routes and probes. nginx used to cap these per IP; Caddy does
    # not, so the app does (security review 2026-12-06, finding 5).
    # Generous: a whole office behind one NAT signs in at nine (the account lock in
    # crm.auth.throttle is the real protection against guessing).
    "login": Limit(60, 60, "ip"),
    "microsoft_auth": Limit(30, 60, "ip"),
    "google_auth": Limit(30, 60, "ip"),
    "csp_report": Limit(60, 60, "ip"),
    "health": Limit(120, 60, "ip"),
    # Microsoft Graph change notifications (#84): many mailboxes, few sender addresses.
    "graph_webhook": Limit(1200, 60, "ip"),
    # Inkommande formulär (#123): per endpoint, counted once the signature verified, and a
    # generous per-IP cap in front of the signature check.
    "inbound_form": Limit(30, 60, "endpoint"),
    "inbound_form_ip": Limit(300, 60, "ip"),
    # ESP webhooks (#142): per connection once the token matched, and a per-IP cap in
    # front of the token check generous enough for one ESP serving many organizations.
    "esp_webhook": Limit(600, 60, "endpoint"),
    "esp_webhook_ip": Limit(3000, 60, "ip"),
    # Website newsletter signups (#143): per IP before the signature, per endpoint once it
    # verified, and per address (keyed hash), where going over is stored as `rejected`
    # and answered like any signup.
    "newsletter_signup_ip": Limit(300, 60, "ip"),
    "newsletter_signup": Limit(30, 60, "endpoint"),
    "newsletter_signup_email": Limit(5, 3600, "endpoint"),
    # Every authenticated /api request (crm.api).
    "api_default": Limit(600, 60, "user"),
    # The public REST API (#135), per API key: both buckets count every request.
    "public_api": Limit(60, 60, "api_key"),
    "public_api_daily": Limit(5000, 86_400, "api_key"),
    # Every /api/v1 request that presents a key, per IP prefix, before the key is looked up:
    # made-up keys must not reach the database without limit. Generous (ten keys at their
    # own limit), since one integration host may serve several organizations.
    "public_api_ip": Limit(600, 60, "ip"),
    # The Claude connector (#391). Tool calls per member; every /api/mcp request per IP
    # prefix before its token is looked up; the OAuth endpoints and, stricter, client
    # registration per IP prefix. Claude calls from Anthropic's cloud, so one prefix
    # carries every member's connection: generous.
    "mcp": Limit(120, 60, "user"),
    "mcp_ip": Limit(1200, 60, "ip"),
    "mcp_oauth": Limit(300, 60, "ip"),
    "mcp_register": Limit(60, 3600, "ip"),
}

# Hitting one of these three times within an hour writes security.export_rate_limited.
EXPORT_BUCKETS = frozenset({"export", "org_export", "gdpr_export"})
EXPORT_ALERT_HITS = 3


def limits(settings: Settings) -> dict[str, Limit]:
    """DEFAULTS with the RATE_LIMITS overrides applied (limit and/or window per bucket)."""
    merged = dict(DEFAULTS)
    for bucket, override in settings.rate_limits.items():
        base = merged.get(bucket)
        if base is None:
            continue  # unknown buckets are rejected when the settings load
        merged[bucket] = Limit(
            override.get("limit", base.limit),
            override.get("window_seconds", base.window_seconds),
            base.per,
        )
    return merged


def ip_id(settings: Settings, ip: str | None) -> str:
    """Keyed hash of the client's /24 or /48 prefix: no plain address in Redis."""
    prefix = truncate_ip(ip) or (ip or "unknown")
    key = settings.session_secret.get_secret_value().encode()
    return hmac.new(key, f"rl-ip:{prefix}".encode(), hashlib.sha256).hexdigest()[:32]


def window_key(
    bucket: str, scope: str, ident: str, window_seconds: int, now: float, namespace: str = ""
) -> str:
    """`crm:rl:[<namespace>:]<bucket>:<scope>:<id>:<window start>` (tests set a namespace)."""
    start = int(now) // window_seconds * window_seconds
    ns = f"{namespace}:" if namespace else ""
    return f"{KEY_PREFIX}:{ns}{bucket}:{scope}:{ident}:{start}"


@dataclass(frozen=True)
class Decision:
    allowed: bool
    count: int
    retry_after: int


class RateLimiter:
    """One per app (`app.state.rate_limiter`); connects lazily."""

    def __init__(self, redis_url: str, *, namespace: str = "") -> None:
        self._url = redis_url
        self._redis: Redis | None = None
        self._down_until = 0.0
        # Tests isolate their counters with a namespace inside crm:rl:.
        self.namespace = namespace

    def _client(self) -> Redis:
        if self._redis is None:
            self._redis = Redis.from_url(self._url, socket_connect_timeout=0.5, socket_timeout=0.5)
        return self._redis

    async def aclose(self) -> None:
        if self._redis is not None:
            await self._redis.aclose()
            self._redis = None

    async def hit(self, bucket: str, scope: str, ident: str, limit: Limit) -> Decision | None:
        """Count one request; None when Redis is unavailable (fail open)."""
        now = time.time()
        if now < self._down_until:
            return None
        key = window_key(bucket, scope, ident, limit.window_seconds, now, self.namespace)
        window_end = (int(now) // limit.window_seconds + 1) * limit.window_seconds
        try:
            async with self._client().pipeline(transaction=True) as pipe:
                pipe.incr(key)
                pipe.expire(key, max(int(window_end - now) + 1, 1))
                count, _ = await pipe.execute()
        except (RedisError, OSError):
            self._down_until = now + OUTAGE_BACKOFF_SECONDS
            logger.warning("ratelimit_unavailable", extra={"bucket": bucket})
            return None
        retry_after = max(int(window_end - now), 1)
        return Decision(count <= limit.limit, int(count), retry_after)

    async def count_export_hit(self, user_id: str) -> int | None:
        """Export-type 429s of one user in the current hour (for the audit alert)."""
        now = time.time()
        key = window_key("export_hits", "user", user_id, 3600, now, self.namespace)
        try:
            async with self._client().pipeline(transaction=True) as pipe:
                pipe.incr(key)
                pipe.expire(key, 3601)
                count, _ = await pipe.execute()
        except (RedisError, OSError):
            return None
        return int(count)


def get_rate_limiter(request: Request) -> RateLimiter:
    state = request.app.state
    limiter: RateLimiter | None = getattr(state, "rate_limiter", None)
    if limiter is None:  # an app built without crm.main (tests): one per app
        limiter = state.rate_limiter = RateLimiter(state.settings.redis_url.get_secret_value())
    namespace = getattr(state, "rate_limit_namespace", None)
    if namespace is not None:
        limiter.namespace = namespace
    return limiter


async def _refuse(
    request: Request,
    bucket: str,
    scope: str,
    ident: str,
    decision: Decision,
    *,
    user_id: str | None,
) -> ApiError:
    logger.warning("rate_limited", extra={"bucket": bucket, "scope": scope, "subject": ident})
    if bucket in EXPORT_BUCKETS and user_id:
        hits = await get_rate_limiter(request).count_export_hit(user_id)
        if hits == EXPORT_ALERT_HITS:
            await _audit_export_limit(request, bucket, user_id, hits)
    return ApiError(
        429,
        "rate_limited",
        headers={"Retry-After": str(decision.retry_after)},
        details={"retry_after": decision.retry_after},
    )


async def _audit_export_limit(request: Request, bucket: str, user_id: str, hits: int) -> None:
    from crm.audit.service import log_platform_audit
    from crm.core.db import Database

    db: Database = request.app.state.db
    try:
        async with db.transaction() as conn:
            await log_platform_audit(
                conn,
                "security.export_rate_limited",
                actor_user_id=None,
                metadata={"user_id": user_id, "bucket": bucket, "hits": hits},
                outcome="denied",
            )
    except Exception:  # an audit failure must not turn a 429 into a 500
        logger.exception("export rate limit audit failed", extra={"bucket": bucket})


async def check(
    request: Request,
    settings: Settings,
    bucket: str,
    *,
    user_id: str | None = None,
    org_id: str | None = None,
    integration_id: str | None = None,
    key: str | None = None,
) -> None:
    """Count the request in `bucket`; raise 429 when over the limit."""
    limit = limits(settings)[bucket]
    if limit.per == "api_key":
        if integration_id is None:
            raise RuntimeError(f"bucket {bucket!r} needs an API key")
        # The key's row id (api_keys.id), never the key itself: safe to log.
        scope, ident = "api_key", integration_id
    elif limit.per == "endpoint":
        if key is None:
            raise RuntimeError(f"bucket {bucket!r} needs a key")
        scope, ident = "endpoint", key
    elif limit.per == "user":
        if user_id is None:
            raise RuntimeError(f"bucket {bucket!r} needs a signed-in user")
        scope, ident = "user", user_id
    elif limit.per == "org":
        if org_id is None:
            raise RuntimeError(f"bucket {bucket!r} needs an organization")
        scope, ident = "org", org_id
    else:
        scope, ident = "ip", ip_id(settings, request.client.host if request.client else None)
    decision = await get_rate_limiter(request).hit(bucket, scope, ident, limit)
    if decision is not None and not decision.allowed:
        raise await _refuse(request, bucket, scope, ident, decision, user_id=user_id)


def rate_limit(bucket: str) -> Callable[..., Awaitable[None]]:
    """FastAPI dependency for `bucket` (DEFAULTS decides per user, org or IP prefix):

    @org_endpoint(router, "POST", "/exports", ..., dependencies=[Depends(rate_limit("export"))])
    """
    if bucket not in DEFAULTS:
        raise ValueError(f"unknown rate limit bucket {bucket!r}")
    per = DEFAULTS[bucket].per
    if per == "api_key":
        # The public API checks these itself once the key is known (crm.public_api.auth).
        raise ValueError(f"bucket {bucket!r} is counted by crm.public_api.auth")
    if per == "endpoint":
        raise ValueError(f"bucket {bucket!r} is checked in its handler with check(key=...)")

    if per == "ip":

        async def by_ip(
            request: Request, settings: Annotated[Settings, Depends(get_settings_dep)]
        ) -> None:
            await check(request, settings, bucket)

        return by_ip

    if per == "user":

        async def by_user(
            request: Request,
            settings: Annotated[Settings, Depends(get_settings_dep)],
            user: Annotated[CurrentUser, Depends(require_user)],
        ) -> None:
            await check(request, settings, bucket, user_id=str(user.id))

        return by_user

    from crm.tenant.context import get_org_context

    async def by_org(
        request: Request,
        settings: Annotated[Settings, Depends(get_settings_dep)],
        ctx: Annotated[Any, Depends(get_org_context)],
    ) -> None:
        await check(request, settings, bucket, user_id=str(ctx.user.id), org_id=str(ctx.org.id))

    return by_org
