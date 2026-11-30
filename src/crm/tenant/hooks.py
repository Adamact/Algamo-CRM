"""Hooks other epics subscribe to when a membership is deactivated (or a member leaves).

    @on_membership_deactivated
    async def stop_mail_sync(conn, ctx, membership): ...

Hooks run inside the deactivation's transaction, in registration order; a hook that
raises rolls the deactivation back. MAIL stops syncing the member's mailbox for this
organization, FUP flags their queue items.
"""

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from crm.tenant.context import OrgContext
    from crm.tenant.tx import Connection

MembershipHook = Callable[["Connection", "OrgContext", dict[str, Any]], Awaitable[None]]

_deactivated: list[MembershipHook] = []


def on_membership_deactivated(hook: MembershipHook) -> MembershipHook:
    """Register a hook (usable as a decorator)."""
    _deactivated.append(hook)
    return hook


def remove_membership_deactivated_hook(hook: MembershipHook) -> None:
    """For tests."""
    if hook in _deactivated:
        _deactivated.remove(hook)


async def run_membership_deactivated(
    conn: "Connection", ctx: "OrgContext", membership: dict[str, Any]
) -> None:
    for hook in list(_deactivated):
        await hook(conn, ctx, membership)
