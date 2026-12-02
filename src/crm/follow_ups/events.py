"""In-process events of the follow-up engine (#87), for later issues to subscribe to.

- `on_follow_up_changed(hook)`: `hook(conn, org_id, contact_id, deal_id)` after every
  engine mutation of a follow-up, in the same transaction. #91 keeps the denormalised
  "Nästa uppföljning" column with it, without editing the engine.
- `on_reply_received(hook)`: `hook(conn, ReplyReceived)` when a reply closed a follow-up
  (`follow_up.reply_received`), for notifications (#96).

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


ChangedHook = Callable[["Connection", UUID, UUID | None, UUID | None], Awaitable[None]]
ReplyHook = Callable[["Connection", ReplyReceived], Awaitable[None]]

_changed: list[ChangedHook] = []
_reply: list[ReplyHook] = []


def on_follow_up_changed(hook: ChangedHook) -> ChangedHook:
    _changed.append(hook)
    return hook


def on_reply_received(hook: ReplyHook) -> ReplyHook:
    _reply.append(hook)
    return hook


def remove_hook(hook: object) -> None:
    """For tests."""
    for hooks in (_changed, _reply):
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
