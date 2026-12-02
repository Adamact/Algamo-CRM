"""In-process events of the follow-up engine (#87), for later issues to subscribe to.

- `on_follow_up_changed(hook)`: `hook(conn, org_id, contact_id, deal_id)` after every
  engine mutation of a follow-up, in the same transaction. #91 keeps the denormalised
  "Nästa uppföljning" column with it, without editing the engine.
- `on_reply_received(hook)`: `hook(conn, ReplyReceived)` when a reply closed a follow-up
  (`follow_up.reply_received`), for notifications (#96).

- `on_reassigned(hook)`: `hook(conn, Reassigned)` when a member handed a follow-up to
  another member (`follow_up.reassigned`, #91), for notifications (#96).

Hooks run in registration order and must be quick; one that raises rolls the change back.
"""

from collections.abc import Awaitable, Callable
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


@dataclass(frozen=True)
class Reassigned:
    organization_id: UUID
    follow_up_id: UUID
    from_user_id: UUID
    to_user_id: UUID
    by_user_id: UUID


ChangedHook = Callable[["Connection", UUID, UUID | None, UUID | None], Awaitable[None]]
ReplyHook = Callable[["Connection", ReplyReceived], Awaitable[None]]

_changed: list[ChangedHook] = []
_reply: list[ReplyHook] = []
_reassigned: list[Callable[["Connection", Reassigned], Awaitable[None]]] = []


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


def remove_hook(hook: object) -> None:
    """For tests."""
    for hooks in (_changed, _reply, _reassigned):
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
    for hook in list(_reassigned):
        await hook(conn, event)
