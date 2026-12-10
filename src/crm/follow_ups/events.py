"""In-process events of the follow-up engine (#87), for later issues to subscribe to.

- `on_follow_up_changed(hook)`: `hook(conn, org_id, contact_id, deal_id)` after every
  engine mutation of a follow-up, in the same transaction. ("Nästa uppföljning" (#93)
  is kept by a trigger on `follow_ups` instead, so merges and erasure keep it too.)
- `on_reply_received(hook)`: `hook(conn, ReplyReceived)` when a reply closed a follow-up
  (`follow_up.reply_received`), for notifications (#96).

- `on_reassigned(hook)`: `hook(conn, Reassigned)` when a member handed a follow-up to
  another member (`follow_up.reassigned`, #91), for notifications (#96).
- `on_batch_reassigned(hook)`: `hook(conn, BatchReassigned)` once for a bulk reassign of
  the queue page (#90): one event for the whole batch, so #96 makes one notification of
  it. Inside `collect_reassigned()` the single-row `Reassigned` events are collected
  instead of delivered; the bulk endpoint then emits them as one `BatchReassigned`.

Hooks run in registration order and must be quick; one that raises rolls the change back.
"""

from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING
from uuid import UUID

if TYPE_CHECKING:
    from crm.tenant.tx import Connection


@dataclass(frozen=True)
class ReplyReceived:
    organization_id: UUID
    follow_up_id: UUID
    owner_user_id: UUID
    contact_id: UUID | None
    # The reply (outreach event) that closed the follow-up: one reply that closes several
    # follow-ups of the same owner makes one notification (#96).
    event_id: UUID | None = None
    # Who recorded the reply; None when mail sync found it. The recorder is not notified.
    actor_user_id: UUID | None = None


@dataclass(frozen=True)
class Reassigned:
    organization_id: UUID
    follow_up_id: UUID
    from_user_id: UUID
    to_user_id: UUID
    by_user_id: UUID


@dataclass(frozen=True)
class BatchReassigned:
    """One bulk reassign (#90): every follow-up the batch handed to `to_user_id`."""

    organization_id: UUID
    to_user_id: UUID
    by_user_id: UUID
    # The request id every history row of the batch carries.
    batch_id: str | None
    items: tuple[Reassigned, ...]


ChangedHook = Callable[["Connection", UUID, UUID | None, UUID | None], Awaitable[None]]
ReplyHook = Callable[["Connection", ReplyReceived], Awaitable[None]]

_changed: list[ChangedHook] = []
_reply: list[ReplyHook] = []
_reassigned: list[Callable[["Connection", Reassigned], Awaitable[None]]] = []
_batch_reassigned: list[Callable[["Connection", BatchReassigned], Awaitable[None]]] = []
# Set by collect_reassigned(): single-row events go here instead of to the hooks.
_collecting: ContextVar[list[Reassigned] | None] = ContextVar("follow_up_reassigned", default=None)


def on_follow_up_changed(hook: ChangedHook) -> ChangedHook:
    _changed.append(hook)
    return hook


def on_reply_received(hook: ReplyHook) -> ReplyHook:
    _reply.append(hook)
    return hook


def on_reassigned(
    hook: Callable[["Connection", Reassigned], Awaitable[None]],
) -> Callable[["Connection", Reassigned], Awaitable[None]]:
    _reassigned.append(hook)
    return hook


def on_batch_reassigned(
    hook: Callable[["Connection", BatchReassigned], Awaitable[None]],
) -> Callable[["Connection", BatchReassigned], Awaitable[None]]:
    _batch_reassigned.append(hook)
    return hook


def remove_hook(hook: object) -> None:
    """For tests."""
    for hooks in (_changed, _reply, _reassigned, _batch_reassigned):
        if hook in hooks:
            hooks.remove(hook)  # type: ignore[arg-type]


async def emit_follow_up_changed(
    conn: "Connection", org_id: UUID, contact_id: UUID | None, deal_id: UUID | None
) -> None:
    for hook in list(_changed):
        await hook(conn, org_id, contact_id, deal_id)


async def emit_reply_received(conn: "Connection", event: ReplyReceived) -> None:
    for hook in list(_reply):
        await hook(conn, event)


async def emit_reassigned(
    conn: "Connection",
    org_id: UUID,
    follow_up_id: UUID,
    from_user_id: UUID,
    to_user_id: UUID,
    by_user_id: UUID,
) -> None:
    event = Reassigned(org_id, follow_up_id, from_user_id, to_user_id, by_user_id)
    collected = _collecting.get()
    if collected is not None:
        collected.append(event)
        return
    for hook in list(_reassigned):
        await hook(conn, event)


@contextmanager
def collect_reassigned() -> Iterator[list[Reassigned]]:
    """Collect the `Reassigned` events raised inside the block instead of delivering them
    (a bulk reassign turns them into one `BatchReassigned`)."""
    collected: list[Reassigned] = []
    token = _collecting.set(collected)
    try:
        yield collected
    finally:
        _collecting.reset(token)


async def emit_batch_reassigned(conn: "Connection", event: BatchReassigned) -> None:
    for hook in list(_batch_reassigned):
        await hook(conn, event)
