"""Seeder `people`: 2-4 fictional contact persons per seeded company (#36).

Names from crm.fictional (often with å/ä/ö), addresses `förnamn.efternamn@<the company's
reserved domain>`, PTS fiction phone numbers, the organization's own outreach statuses and
its editing members as owners. Re-running without --reset changes nothing.
"""

import random

from crm.auth.permissions import permissions_for
from crm.domain.contact_fields import normalize_phone
from crm.fictional import email_for
from crm.fictional.names import person_name
from crm.fictional.phones import fiction_phone
from crm.seed.runner import SeedContext, Seeder

TITLES = (
    "VD",
    "Ekonomichef",
    "Controller",
    "CFO",
    "Inköpsansvarig",
    "Marknadschef",
    "Redovisningsekonom",
    "Kommunikatör",
)


async def run(ctx: SeedContext) -> None:
    for key, org_id in sorted(ctx.ids["organization"].items()):
        rng = random.Random(f"{ctx.seed}:people:{key}")  # noqa: S311 - fictional data
        await ctx.set_org(org_id)
        cur = await ctx.conn.execute(
            "select value from field_options"
            " where organization_id = current_setting('app.org_id')::uuid"
            " and object_type = 'person' and field_key = 'outreach_status' and is_active"
            " and deleted_at is null order by position"
        )
        statuses = [row["value"] for row in await cur.fetchall()]
        if not statuses:
            continue
        cur = await ctx.conn.execute(
            "select user_id, role from memberships"
            " where organization_id = current_setting('app.org_id')::uuid and status = 'active'"
            " order by user_id"
        )
        owners = [
            r["user_id"]
            for r in await cur.fetchall()
            if "records.write" in permissions_for(r["role"])
        ]
        cur = await ctx.conn.execute(
            "select id, domain from companies"
            " where organization_id = current_setting('app.org_id')::uuid order by id"
        )
        for company in await cur.fetchall():
            used: set[str] = set()
            for index in range(rng.randint(2, 4)):
                first, last = person_name(rng)
                email = email_for(first, last, company["domain"] or "exempel.test")
                if email in used:
                    continue
                used.add(email)
                person_id = ctx.stable_id("person", f"{key}:{company['id']}:{index}")
                await ctx.conn.execute(
                    """
                    insert into people (id, organization_id, first_name, last_name, job_title,
                        company_id, phone, outreach_status, owner_user_id, created_at, updated_at)
                    values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    on conflict (id) do nothing
                    """,
                    (
                        person_id,
                        org_id,
                        first,
                        last,
                        rng.choice(TITLES),
                        company["id"],
                        normalize_phone(fiction_phone(rng, mobile=True)),
                        rng.choice(statuses),
                        rng.choice(owners) if owners else None,
                        ctx.base_date,
                        ctx.base_date,
                    ),
                )
                await ctx.conn.execute(
                    """
                    insert into person_emails (id, organization_id, person_id, email, is_primary,
                        label, created_at, updated_at)
                    values (%s, %s, %s, %s, true, 'work', %s, %s)
                    on conflict do nothing
                    """,
                    (
                        ctx.stable_id("person_email", f"{key}:{company['id']}:{index}"),
                        org_id,
                        person_id,
                        email,
                        ctx.base_date,
                        ctx.base_date,
                    ),
                )


SEEDER = Seeder("people", ("companies",), run)
