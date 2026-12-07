"""Domain events of the Kunder services (#79) other epics subscribe to:

    @on_contact_emails_changed
    async def rematch(conn, ctx, event): ...

- `ContactEmailsChanged`: a contact was created or restored, or one of its addresses was
  added, changed or removed (imports #60 and merges #62 emit the same).
- `CompanyDomainChanged`: a company's domain was set, changed or cleared, or the company
  was restored.
- `TaskAssigned` and `TaskCompleted` (#94), for notifications (#96) and record pages (#95).

Hooks run inside the service's transaction, in registration order; they must be quick
(enqueue work, never call Microsoft Graph inline). A hook that raises rolls the change
back.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING
from uuid import UUID

if TYPE_CHECKING:
    from crm.tenant.context import OrgContext
    from crm.tenant.tx import Connection


@dataclass(frozen=True)
class ContactEmailsChanged:
    organization_id: UUID
    person_id: UUID
    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()
    # created | email_added | email_changed | email_removed | restored
    reason: str = "email_added"


@dataclass(frozen=True)
class CompanyDomainChanged:
    organization_id: UUID
    company_id: UUID
    old_domain: str | None
    new_domain: str | None


@dataclass(frozen=True)
class TaskAssigned:
    """`task.assigned` (#94): someone made another member the assignee, on create or by
    reassigning. Never emitted when a member assigns a task to themselves."""

    organization_id: UUID
    task_id: UUID
    old_assignee_user_id: UUID | None
    new_assignee_user_id: UUID
    assigned_by_user_id: UUID


@dataclass(frozen=True)
class TaskCompleted:
    """`task.completed` (#94): the task's status became done."""

    organization_id: UUID
    task_id: UUID
    assignee_user_id: UUID | None
    completed_by_user_id: UUID


ContactHook = Callable[["Connection", "OrgContext", ContactEmailsChanged], Awaitable[None]]
CompanyHook = Callable[["Connection", "OrgContext", CompanyDomainChanged], Awaitable[None]]
TaskAssignedHook = Callable[["Connection", "OrgContext", TaskAssigned], Awaitable[None]]
TaskCompletedHook = Callable[["Connection", "OrgContext", TaskCompleted], Awaitable[None]]

_contact_hooks: list[ContactHook] = []
_company_hooks: list[CompanyHook] = []
_task_assigned_hooks: list[TaskAssignedHook] = []
_task_completed_hooks: list[TaskCompletedHook] = []


def on_task_assigned(hook: TaskAssignedHook) -> TaskAssignedHook:
    _task_assigned_hooks.append(hook)
    return hook


def on_task_completed(hook: TaskCompletedHook) -> TaskCompletedHook:
    _task_completed_hooks.append(hook)
    return hook


async def emit_task_assigned(conn: "Connection", ctx: "OrgContext", event: TaskAssigned) -> None:
    for hook in list(_task_assigned_hooks):
        await hook(conn, ctx, event)


async def emit_task_completed(conn: "Connection", ctx: "OrgContext", event: TaskCompleted) -> None:
    for hook in list(_task_completed_hooks):
        await hook(conn, ctx, event)


def on_contact_emails_changed(hook: ContactHook) -> ContactHook:
    _contact_hooks.append(hook)
    return hook


def on_company_domain_changed(hook: CompanyHook) -> CompanyHook:
    _company_hooks.append(hook)
    return hook


def remove_hook(hook: object) -> None:
    """For tests."""
    for hooks in (_contact_hooks, _company_hooks, _task_assigned_hooks, _task_completed_hooks):
        if hook in hooks:
            hooks.remove(hook)  # type: ignore[arg-type]


async def emit_contact_emails_changed(
    conn: "Connection", ctx: "OrgContext", event: ContactEmailsChanged
) -> None:
    for hook in list(_contact_hooks):
        await hook(conn, ctx, event)


async def emit_company_domain_changed(
    conn: "Connection", ctx: "OrgContext", event: CompanyDomainChanged
) -> None:
    if event.old_domain == event.new_domain:
        return
    for hook in list(_company_hooks):
        await hook(conn, ctx, event)
