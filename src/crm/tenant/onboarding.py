"""Kom igång (#29): the getting-started checklist on a new organization's start page.

Each epic adds its own step:

    register_onboarding_step(
        "import", "onboarding.steps.import", "/o/{org_slug}/import",
        permission="records.write", is_done=has_imported,
    )

`is_done(conn, ctx)` must be a cheap count query: the list is loaded on every visit to the
start page. A caller only sees the steps whose permission they have (so members and
Läsare see none). Dismissing hides the card for the whole organization, stored in
`settings.general.onboarding_dismissed` through `update_org_settings` (#23): recorded in
history and in the audit log as `org.settings_updated`.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict

from crm.auth.permissions import Permission, can
from crm.core import clock
from crm.tenant.context import OrgContext
from crm.tenant.settings import (
    get_org_settings,
    register_settings_section,
    update_org_settings,
)
from crm.tenant.tx import Connection

IsDone = Callable[[Connection, OrgContext], Awaitable[bool]]


class GeneralSettings(BaseModel):
    """`settings.general`: the template the organization was created from (#28) and the
    Kom igång card's state."""

    model_config = ConfigDict(extra="allow")

    template: str | None = None
    onboarding_dismissed: bool = False


GENERAL = register_settings_section("general", GeneralSettings)


@dataclass(frozen=True)
class OnboardingStep:
    id: str
    label_key: str
    # App path with an {org_slug} placeholder.
    href: str
    permission: Permission
    is_done: IsDone


_STEPS: dict[str, OnboardingStep] = {}


def register_onboarding_step(
    id: str, label_key: str, href: str, *, permission: Permission, is_done: IsDone
) -> OnboardingStep:
    step = OnboardingStep(id, label_key, href, permission, is_done)
    _STEPS[id] = step
    return step


def unregister_onboarding_step(id: str) -> None:
    """For tests."""
    _STEPS.pop(id, None)


async def checklist(conn: Connection, ctx: OrgContext) -> dict[str, Any]:
    visible = [step for step in _STEPS.values() if can(ctx, step.permission)]
    settings = await get_org_settings(conn, ctx, "general")
    steps = [
        {
            "id": step.id,
            "label_key": step.label_key,
            "href": step.href.format(org_slug=ctx.org.slug),
            "done": await step.is_done(conn, ctx),
        }
        for step in visible
    ]
    return {
        "dismissed": bool(getattr(settings, "onboarding_dismissed", False)),
        "steps": steps,
        "done": sum(1 for step in steps if step["done"]),
        "total": len(steps),
    }


async def set_dismissed(conn: Connection, ctx: OrgContext, dismissed: bool) -> None:
    await update_org_settings(conn, ctx, "general", {"onboarding_dismissed": dismissed})


# --- The two steps every organization has ---------------------------------------------


async def _settings_saved(conn: Connection, ctx: OrgContext) -> bool:
    """Done after a user first saved Allmänt: a user-made change to the organization's
    own fields (not the Kom igång state itself)."""
    cur = await conn.execute(
        """
        select exists (
            select 1 from record_events
            where organization_id = %s and entity_type = 'organization' and entity_id = %s
              and action = 'updated' and actor_type = 'user'
              and (field is null or field not like 'settings.%%')
        ) as done
        """,
        (ctx.org.id, ctx.org.id),
    )
    row = await cur.fetchone()
    return bool(row and row["done"])


async def _members_invited(conn: Connection, ctx: OrgContext) -> bool:
    """Done when there is more than one active member or a pending invitation."""
    cur = await conn.execute(
        """
        select (select count(*) from memberships
                where organization_id = %(org)s and status = 'active') > 1
            or exists (select 1 from invitations
                       where organization_id = %(org)s and accepted_at is null
                         and revoked_at is null and deleted_at is null
                         and expires_at > %(now)s) as done
        """,
        {"org": ctx.org.id, "now": clock.now()},
    )
    row = await cur.fetchone()
    return bool(row and row["done"])


register_onboarding_step(
    "settings",
    "onboarding.steps.settings",
    "/o/{org_slug}/settings/general",
    permission="org.settings.update",
    is_done=_settings_saved,
)
register_onboarding_step(
    "invite",
    "onboarding.steps.invite",
    "/o/{org_slug}/settings/members",
    permission="members.invite",
    is_done=_members_invited,
)
