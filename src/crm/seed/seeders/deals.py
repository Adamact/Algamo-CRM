"""Seeder `deals`: 10-20 fictional deals per dev organization across its stages (#37).

Every stage of every pipeline gets at least one deal (#260), won and lost included, so no
column of the kanban and no stage filter is empty in a demo; the rest are spread at
random. Deals belong to seeded companies, with one of the company's people as contact.
The sales organization gets Attestro-like amounts (990 kr/mån and up), the others one-time
or yearly amounts. Positions are fractional keys, closed deals get `closed_at`.
Re-running without --reset changes nothing.
"""

import random
from datetime import timedelta

from crm.kunder.fractional import key_between
from crm.seed.runner import SeedContext, Seeder

MONTHLY = (99000, 149000, 249000, 399000)  # öre: 990, 1 490, 2 490, 3 990 kr/mån
LOST_REASONS = ("För dyrt just nu", "Valde en annan leverantör", "Ingen budget i år")


async def run(ctx: SeedContext) -> None:
    for key, org_id in sorted(ctx.ids["organization"].items()):
        rng = random.Random(f"{ctx.seed}:deals:{key}")  # noqa: S311 - fictional data
        await ctx.set_org(org_id)
        cur = await ctx.conn.execute(
            "select p.id as pipeline_id, p.kind, p.currency, s.id, s.category"
            " from pipelines p join pipeline_stages s on s.pipeline_id = p.id"
            " where p.organization_id = current_setting('app.org_id')::uuid"
            " and p.deleted_at is null and s.deleted_at is null"
            " order by p.position, p.id, s.position"
        )
        stages = list(await cur.fetchall())
        if not stages:
            continue
        cur = await ctx.conn.execute(
            "select c.id, c.name, c.owner_user_id,"
            " (select p.id from people p where p.company_id = c.id"
            " order by p.id limit 1) as contact"
            " from companies c where c.organization_id = current_setting('app.org_id')::uuid"
            " order by c.id"
        )
        companies = list(await cur.fetchall())
        if not companies:
            continue
        positions: dict[object, str | None] = {}
        count = max(rng.randint(10, 20), len(stages))
        for index in range(count):
            company = rng.choice(companies)
            # One deal per stage first, then at random.
            stage = stages[index] if index < len(stages) else rng.choice(stages)
            sales = stage["kind"] == "sales" and key == "demo-programvara"
            if sales:
                amount, interval = rng.choice(MONTHLY), "monthly"
            else:
                amount = rng.randint(5, 150) * 100_000
                interval = rng.choice(("one_time", "yearly"))
            position = key_between(positions.get(stage["id"]), None)
            positions[stage["id"]] = position
            closed = stage["category"] in ("won", "lost")
            await ctx.conn.execute(
                """
                insert into deals (id, organization_id, name, pipeline_id, stage_id,
                    amount_minor, currency, amount_interval, expected_close_date, company_id,
                    primary_contact_id, owner_user_id, stage_changed_at, closed_at,
                    lost_reason, position, created_at, updated_at)
                values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                on conflict (id) do nothing
                """,
                (
                    ctx.stable_id("deal", f"{key}:{index}"),
                    org_id,
                    f"{company['name']}" + (": Attestro" if sales else ""),
                    stage["pipeline_id"],
                    stage["id"],
                    amount,
                    stage["currency"],
                    interval,
                    (ctx.base_date + timedelta(days=rng.randint(7, 120))).date(),
                    company["id"],
                    company["contact"],
                    company["owner_user_id"],
                    ctx.base_date,
                    ctx.base_date if closed else None,
                    rng.choice(LOST_REASONS) if stage["category"] == "lost" else None,
                    position,
                    ctx.base_date,
                    ctx.base_date,
                ),
            )


SEEDER = Seeder("deals", ("people",), run)
