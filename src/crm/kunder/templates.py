"""Template seeding (#35): every organization starts from a template.

The templates are the ones org creation offers (#28): `sales_b2b` (Försäljning, e.g.
Älgamo's demo-led sales), `sponsorship` (Sponsring, a partner organization's pipeline) and
`empty` (Enkel). Object issues register their parts:

    async def deal_stages(conn, org_id):
        await seed_options(conn, org_id, "deal", "stage", B2B_STAGES)

    register_template_part("sales_b2b", deal_stages)

A part must be idempotent (seed_options is). New organizations are seeded in their
creation transaction; existing ones with `crm kunder-seed --org <slug> --template <t>`.
Parts run as the `system` actor, so their rows have history.
"""

from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

from crm.tenant.hooks import on_organization_created
from crm.tenant.org_creation import TEMPLATES
from crm.tenant.tx import Connection

TemplatePart = Callable[[Connection, UUID], Awaitable[None]]

_parts: dict[str, list[TemplatePart]] = {template: [] for template in TEMPLATES}


class UnknownTemplate(ValueError):
    pass


def register_template_part(template: str, part: TemplatePart) -> Callable[[], None]:
    """Seed `part` into organizations with this template; returns the remover (tests)."""
    if template not in _parts:
        raise UnknownTemplate(template)
    _parts[template].append(part)

    def unregister() -> None:
        if part in _parts[template]:
            _parts[template].remove(part)

    return unregister


_ACTOR = """
select current_setting('app.actor_type', true) as actor_type,
       current_setting('app.user_id', true) as user_id,
       current_setting('app.source', true) as source
"""
_SET = """
select set_config('app.actor_type', %s, true), set_config('app.user_id', %s, true),
       set_config('app.source', %s, true)
"""


async def seed_kunder_defaults(conn: Connection, org_id: UUID, template: str) -> None:
    """Run the template's parts for the organization in the current transaction (whose
    `app.org_id` is `org_id`), as the system actor; the caller's actor is restored after."""
    if template not in _parts:
        raise UnknownTemplate(template)
    cur = await conn.execute("select current_setting('app.org_id', true) as org")
    row = await cur.fetchone()
    if row is None or row["org"] != str(org_id):
        raise RuntimeError("seed_kunder_defaults needs app.org_id set to the organization")
    cur = await conn.execute(_ACTOR)
    saved = await cur.fetchone()
    assert saved is not None  # noqa: S101
    # The source stays (e.g. `seed` for the dev seed); the default is `system`.
    await conn.execute(_SET, ("system", "", saved["source"] or "system"))
    try:
        for part in list(_parts[template]):
            await part(conn, org_id)
    finally:
        await conn.execute(
            _SET, (saved["actor_type"] or "", saved["user_id"] or "", saved["source"] or "")
        )


@on_organization_created
async def _seed_new_organization(
    conn: Connection, organization: dict[str, Any], template: str
) -> None:
    await seed_kunder_defaults(conn, organization["id"], template)
