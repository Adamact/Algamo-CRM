"""`on_outreach_event`: tell other code that an outreach was recorded, **after** the
transaction that recorded it has committed (#81). The follow-up epic subscribes (#89);
it may also read `outreach_events` directly.

    @on_outreach_event
    async def handle(event: OutreachEvent) -> None: ...

Code that records events wraps its transaction in `after_commit()` and calls `queue()`
inside it:

    async with after_commit():
        async with org_tx(ctx) as conn:
            ...
            queue(OutreachEvent(...))

The subscribers run when the block ends without an error, so never for a transaction that
rolled back. A failing subscriber is logged and does not affect the others or the caller.
"""

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

logger = logging.getLogger("crm.mail.outreach")


@dataclass(frozen=True)
class OutreachEvent:
    organization_id: UUID
    event_id: UUID
    contact_id: UUID
    # sent | received | reply | auto_reply | bounce
    type: str
    # graph | manual | import
    source: str
    occurred_at: datetime
    recipient_role: str | None = None
    user_id: UUID | None = None
    deal_id: UUID | None = None
    email_draft_id: UUID | None = None


Subscriber = Callable[[OutreachEvent], Awaitable[None]]

_subscribers: list[Subscriber] = []
_pending: ContextVar[list[OutreachEvent] | None] = ContextVar("outreach_pending", default=None)


def on_outreach_event(subscriber: Subscriber) -> Subscriber:
    _subscribers.append(subscriber)
    return subscriber


def unsubscribe(subscriber: Subscriber) -> None:
    """For tests."""
    if subscriber in _subscribers:
        _subscribers.remove(subscriber)


def queue(event: OutreachEvent) -> None:
    """Remember the event until the surrounding `after_commit()` block ends."""
    pending = _pending.get()
    if pending is None:
        # A caller forgot the block: the event is recorded, but nobody is told.
        logger.error("outreach event queued outside after_commit()")
        return
    pending.append(event)


@asynccontextmanager
async def after_commit() -> AsyncIterator[None]:
    """Collect the events queued inside the block and hand them to the subscribers when
    it ends without an error. Nested blocks deliver with the outermost one."""
    if _pending.get() is not None:
        yield
        return
    collected: list[OutreachEvent] = []
    token = _pending.set(collected)
    try:
        yield
    finally:
        _pending.reset(token)
    # Only reached without an exception: the transactions inside have committed.
    for event in collected:
        for subscriber in list(_subscribers):
            try:
                await subscriber(event)
            except Exception:
                logger.exception("outreach subscriber failed")
