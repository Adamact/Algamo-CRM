"""Seeder `sponsorship`: fictional sponsor deals for the dev partner organization (#49).

Five deals of each sponsorship pipeline get a package (seeded by the template), the
season and two or three contributions, some of them received; their amount becomes the
sum of the contributions. Re-running without --reset changes nothing.
"""

import random

from crm.seed.runner import SeedContext, Seeder

CONTRIBUTIONS = (
    ("money", "Kontant bidrag", (10_000, 20_000, 30_000)),
    ("product", "Material till bygget", (5_000, 15_000)),
    ("service", "Bearbetningstimmar", (8_000, 12_000)),
    ("discount", "Rabatt på reservdelar", (3_000, 6_000)),
)


async def run(ctx: SeedContext) -> None:
    for key, org_id in sorted(ctx.ids["organization"].items()):
        rng = random.Random(f"{ctx.seed}:sponsorship:{key}")  # noqa: S311 - fictional data
        await ctx.set_org(org_id)
        cur = await ctx.conn.execute(
            "select id from sponsorship_packages"
            " where organization_id = current_setting('app.org_id')::uuid"
            " and deleted_at is null order by position"
        )
        packages = [row["id"] for row in await cur.fetchall()]
        cur = await ctx.conn.execute(
            "select d.id from deals d join pipelines p on p.id = d.pipeline_id"
            " where d.organization_id = current_setting('app.org_id')::uuid"
            " and p.kind = 'sponsorship' and d.deleted_at is null"
            " and d.sponsorship_package_id is null order by d.id limit 5"
        )
        deals = [row["id"] for row in await cur.fetchall()]
        if not packages or not deals:
            continue
        for deal_id in deals:
            chosen = rng.sample(CONTRIBUTIONS, rng.randint(2, 3))
            for position, (kind, description, values) in enumerate(chosen, start=1):
                received = rng.random() < 0.4
                await ctx.conn.execute(
                    "insert into deal_contributions (organization_id, deal_id, type, description,"
                    " estimated_value_minor, status, received_at, position)"
                    " values (%s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        org_id,
                        deal_id,
                        kind,
                        description,
                        rng.choice(values) * 100,
                        "received" if received else "promised",
                        ctx.base_date.date() if received else None,
                        position,
                    ),
                )
            await ctx.conn.execute(
                "update deals set sponsorship_package_id = %s, season = %s,"
                " amount_interval = 'one_time', amount_minor = (select sum(estimated_value_minor)"
                " from deal_contributions c where c.deal_id = deals.id and c.deleted_at is null)"
                " where id = %s",
                (rng.choice(packages), rng.choice(("2025/26", "2026/27")), deal_id),
            )


SEEDER = Seeder("sponsorship", ("deals",), run)
