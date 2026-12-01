"""Seeder `tasks`: a few fictional tasks per dev organization (#41), some of them overdue.

Each task links a seeded company (and its first contact when it has one) and is assigned
to the company's owner. Due dates spread around the seed's base date, so Mina uppgifter
shows Försenade, I dag, Kommande and Utan datum. Re-running without --reset changes
nothing.
"""

import random
from datetime import timedelta

from crm.seed.runner import SeedContext, Seeder

TITLES = (
    "Skicka referenscase",
    "Boka demo",
    "Påminn om logga till bilen",
    "Ring och följ upp offerten",
    "Skicka avtalsförslag",
    "Uppdatera kontaktuppgifter",
    "Förbered presentation",
)


async def run(ctx: SeedContext) -> None:
    for key, org_id in sorted(ctx.ids["organization"].items()):
        rng = random.Random(f"{ctx.seed}:tasks:{key}")  # noqa: S311 - fictional data
        await ctx.set_org(org_id)
        cur = await ctx.conn.execute(
            "select c.id, c.owner_user_id,"
            " (select p.id from people p where p.company_id = c.id"
            " order by p.id limit 1) as contact"
            " from companies c where c.organization_id = current_setting('app.org_id')::uuid"
            " and c.owner_user_id is not null order by c.id"
        )
        companies = list(await cur.fetchall())
        if not companies:
            continue
        for index in range(rng.randint(5, 9)):
            company = rng.choice(companies)
            task_id = ctx.stable_id("task", f"{key}:{index}")
            offset = rng.choice((-10, -3, -1, 0, 0, 2, 7, 14, None))
            due = (ctx.base_date + timedelta(days=offset)).date() if offset is not None else None
            done = rng.random() < 0.2
            cur = await ctx.conn.execute(
                """
                insert into tasks (id, organization_id, title, due_date, status,
                    assignee_user_id, completed_at, completed_by_user_id, created_at, updated_at)
                values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                on conflict (id) do nothing returning id
                """,
                (
                    task_id,
                    org_id,
                    rng.choice(TITLES),
                    due,
                    "done" if done else rng.choice(("todo", "todo", "in_progress")),
                    company["owner_user_id"],
                    ctx.base_date if done else None,
                    company["owner_user_id"] if done else None,
                    ctx.base_date,
                    ctx.base_date,
                ),
            )
            if await cur.fetchone() is None:
                continue
            targets = [("company_id", company["id"])]
            if company["contact"]:
                targets.append(("person_id", company["contact"]))
            for column, target in targets:
                await ctx.conn.execute(
                    f"insert into task_links (organization_id, task_id, {column})"  # noqa: S608
                    " values (%s, %s, %s)",
                    (org_id, task_id, target),
                )


SEEDER = Seeder("tasks", ("deals",), run)
