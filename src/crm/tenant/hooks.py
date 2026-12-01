"""Hooks other epics subscribe to: a membership is deactivated (or a member leaves), and
an organization is created (#28) and a handover completes (#31), at the end of this module.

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


# --- Organization created (#28) -----------------------------------------------------------

OrganizationHook = Callable[["Connection", dict[str, Any], str], Awaitable[None]]

_org_created: list[OrganizationHook] = []


def on_organization_created(hook: OrganizationHook) -> OrganizationHook:
    """Register a hook that seeds a new organization from its template (usable as a
    decorator). Called as `hook(conn, organization, template)` inside the creation's
    transaction (scoped to the new organization), in registration order; a hook that
    raises rolls the whole creation back. `organization` has id, name, slug, kind and
    default_locale; `template` is `sales_b2b`, `sponsorship` or `empty`. KUN registers
    deal stages (B2B), sponsorship stages and package tiers; FUP its follow-up defaults."""
    _org_created.append(hook)
    return hook


def remove_organization_created_hook(hook: OrganizationHook) -> None:
    """For tests."""
    if hook in _org_created:
        _org_created.remove(hook)


async def run_organization_created(
    conn: "Connection", organization: dict[str, Any], template: str
) -> None:
    for hook in list(_org_created):
        await hook(conn, organization, template)


# --- Handover completed (#31) ---------------------------------------------------------------

HandoverHook = Callable[["Connection", "OrgContext", Any], Awaitable[None]]

_handover_completed: list[HandoverHook] = []


def on_handover_completed(hook: HandoverHook) -> HandoverHook:
    """Register a hook called as `hook(conn, ctx, summary)` after a handover, inside its
    transaction (`summary`: crm.tenant.handover.HandoverSummary with from/to user ids,
    counts per entity type, skipped and note). FUP notifies the receiver in-app; never by
    email (R1). A hook that raises rolls the handover back."""
    _handover_completed.append(hook)
    return hook


def remove_handover_completed_hook(hook: HandoverHook) -> None:
    """For tests."""
    if hook in _handover_completed:
        _handover_completed.remove(hook)


async def run_handover_completed(conn: "Connection", ctx: "OrgContext", summary: Any) -> None:
    for hook in list(_handover_completed):
        await hook(conn, ctx, summary)
