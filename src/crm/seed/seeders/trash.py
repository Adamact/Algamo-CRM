"""Seeder `trash`: soft-deleted records with history in each dev organization (#260).

So the Papperskorg, restore and the "(raderad)" states can be shown and checked. The
seeder adds its own fictional records instead of deleting other seeders' rows, so the
outreach, tasks and deals those seed stay as they are. Per organization:

- a company with a contact, a deal and a task, all four in the Papperskorg (restoring the
  contact asks to restore the company too);
- a contact at a seeded company, in the Papperskorg;
- a deal at a seeded company with that contact, deleted and restored again: its timeline
  shows created, deleted and restored, and it names a "(raderad)" contact.

The deletions are made by an organization member who may delete records: that member is
`deleted_by_user_id` and the history trigger's actor, as when the member deletes in the
app (source `seed`). Dates are relative to the seed's base date. Re-running without
--reset changes nothing: a row that already exists is neither deleted nor restored again.
"""

import random
from datetime import timedelta
from typing import Any
from uuid import UUID

from crm.auth.permissions import permissions_for
from crm.domain.contact_fields import normalize_phone
from crm.fictional.companies import company_name
from crm.fictional.names import person_name
from crm.fictional.phones import fiction_phone
from crm.kunder.fractional import key_between
from crm.seed.runner import SeedContext, Seeder


async def _deleter(ctx: SeedContext) -> UUID | None:
    """The first active member (by user id) who may delete records."""
    cur = await ctx.conn.execute(
        "select user_id, role from memberships"
        " where organization_id = current_setting('app.org_id')::uuid and status = 'active'"
        " order by user_id"
    )
    for row in await cur.fetchall():
        if "records.delete" in permissions_for(row["role"]):
            return row["user_id"]
    return None


async def _act_as(ctx: SeedContext, user_id: UUID | None) -> None:
    """The history actor of the next writes: the member, or back to System (seed)."""
    await ctx.conn.execute(
        "select set_config('app.actor_type', %s, true), set_config('app.user_id', %s, true)",
        ("user" if user_id else "system", str(user_id) if user_id else ""),
    )


async def _insert(ctx: SeedContext, sql: str, params: tuple[Any, ...]) -> bool:
    """Insert one row; False when it exists already (a re-run)."""
    cur = await ctx.conn.execute(sql + " on conflict (id) do nothing returning id", params)
    return await cur.fetchone() is not None


async def _set_deleted(
    ctx: SeedContext, table: str, row_id: UUID, deleted_by: UUID, at: object
) -> None:
    await ctx.conn.execute(
        f"update {table} set deleted_at = %s, deleted_by_user_id = %s"  # noqa: S608 - fixed names
        " where organization_id = current_setting('app.org_id')::uuid and id = %s"
        " and deleted_at is null",
        (at, deleted_by, row_id),
    )


async def _restore(ctx: SeedContext, table: str, row_id: UUID) -> None:
    await ctx.conn.execute(
        f"update {table} set deleted_at = null, deleted_by_user_id = null"  # noqa: S608
        " where organization_id = current_setting('app.org_id')::uuid and id = %s",
        (row_id,),
    )


async def _first_open_stage(ctx: SeedContext) -> dict[str, Any] | None:
    cur = await ctx.conn.execute(
        "select p.id as pipeline_id, p.currency, s.id,"
        " (select max(d.position) from deals d where d.stage_id = s.id) as last_position"
        " from pipelines p join pipeline_stages s on s.pipeline_id = p.id"
        " where p.organization_id = current_setting('app.org_id')::uuid and p.is_default"
        " and p.deleted_at is null and s.deleted_at is null and s.category = 'open'"
        " order by s.position limit 1"
    )
    return await cur.fetchone()


async def _first_option(ctx: SeedContext, object_type: str, field_key: str) -> str | None:
    cur = await ctx.conn.execute(
        "select value from field_options"
        " where organization_id = current_setting('app.org_id')::uuid"
        " and object_type = %s and field_key = %s and is_active and deleted_at is null"
        " order by position limit 1",
        (object_type, field_key),
    )
    row = await cur.fetchone()
    return row["value"] if row else None


def _deal_params(
    ctx: SeedContext,
    rng: random.Random,
    stage: dict[str, Any],
    owner: UUID,
    position: str,
    row: tuple[UUID, UUID, str, UUID, UUID],
) -> tuple[Any, ...]:
    deal_id, org_id, title, company_id, contact_id = row
    return (
        deal_id,
        org_id,
        title,
        stage["pipeline_id"],
        stage["id"],
        rng.randint(5, 60) * 100_000,
        stage["currency"],
        "one_time",
        (ctx.base_date + timedelta(days=rng.randint(30, 90))).date(),
        company_id,
        contact_id,
        owner,
        ctx.base_date,
        position,
        ctx.base_date,
        ctx.base_date,
    )


INSERT_DEAL = (
    "insert into deals (id, organization_id, name, pipeline_id, stage_id,"
    " amount_minor, currency, amount_interval, expected_close_date, company_id,"
    " primary_contact_id, owner_user_id, stage_changed_at, position, created_at,"
    " updated_at) values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
)
INSERT_PERSON = (
    "insert into people (id, organization_id, first_name, last_name, company_id,"
    " outreach_status, phone, owner_user_id, created_at, updated_at)"
    " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
)


async def _seeded_company(ctx: SeedContext, rng: random.Random) -> dict[str, Any] | None:
    cur = await ctx.conn.execute(
        "select id, name, owner_user_id from companies"
        " where organization_id = current_setting('app.org_id')::uuid and deleted_at is null"
        " order by id"
    )
    companies = list(await cur.fetchall())
    return rng.choice(companies) if companies else None


async def run(ctx: SeedContext) -> None:
    for key, org_id in sorted(ctx.ids["organization"].items()):
        rng = random.Random(f"{ctx.seed}:trash:{key}")  # noqa: S311 - fictional data
        await ctx.set_org(org_id)
        deleter = await _deleter(ctx)
        stage = await _first_open_stage(ctx)
        other = await _seeded_company(ctx, rng)
        company_status = await _first_option(ctx, "company", "status")
        outreach_status = await _first_option(ctx, "person", "outreach_status")
        if (
            deleter is None
            or stage is None
            or other is None
            or company_status is None
            or outreach_status is None
        ):
            continue
        cur = await ctx.conn.execute(
            "select name from companies where organization_id = current_setting('app.org_id')::uuid"
        )
        names = {row["name"] for row in await cur.fetchall()}
        name = company_name(rng)
        while name in names:
            name = company_name(rng)
        deleted_at = ctx.base_date + timedelta(days=rng.randint(20, 40))
        first_position = key_between(stage["last_position"], None)
        second_position = key_between(first_position, None)

        # 1. A company with a contact, a deal and a task, all in the Papperskorg.
        company_id = ctx.stable_id("trash_company", key)
        person_id = ctx.stable_id("trash_person", f"{key}:company")
        deal_id = ctx.stable_id("trash_deal", f"{key}:company")
        task_id = ctx.stable_id("trash_task", key)
        first, last = person_name(rng)
        if await _insert(
            ctx,
            "insert into companies (id, organization_id, name, status, city, owner_user_id,"
            " created_at, updated_at) values (%s, %s, %s, %s, %s, %s, %s, %s)",
            (
                company_id,
                org_id,
                name,
                company_status,
                "Örebro",
                deleter,
                ctx.base_date,
                ctx.base_date,
            ),
        ):
            await _insert(
                ctx,
                INSERT_PERSON,
                (
                    person_id,
                    org_id,
                    first,
                    last,
                    company_id,
                    outreach_status,
                    normalize_phone(fiction_phone(rng, mobile=True)),
                    deleter,
                    ctx.base_date,
                    ctx.base_date,
                ),
            )
            await _insert(
                ctx,
                INSERT_DEAL,
                _deal_params(
                    ctx,
                    rng,
                    stage,
                    deleter,
                    first_position,
                    (deal_id, org_id, name, company_id, person_id),
                ),
            )
            await _insert(
                ctx,
                "insert into tasks (id, organization_id, title, due_date, status,"
                " assignee_user_id, created_at, updated_at)"
                " values (%s, %s, %s, %s, 'todo', %s, %s, %s)",
                (
                    task_id,
                    org_id,
                    "Skicka välkomstmejl",
                    (ctx.base_date + timedelta(days=14)).date(),
                    deleter,
                    ctx.base_date,
                    ctx.base_date,
                ),
            )
            await ctx.conn.execute(
                "insert into task_links (organization_id, task_id, company_id) values (%s, %s, %s)",
                (org_id, task_id, company_id),
            )
            await _act_as(ctx, deleter)
            for table, row_id in (
                ("tasks", task_id),
                ("deals", deal_id),
                ("people", person_id),
                ("companies", company_id),
            ):
                await _set_deleted(ctx, table, row_id, deleter, deleted_at)
            await _act_as(ctx, None)

        # 2. A contact at a seeded company in the Papperskorg, and 3. a deal naming that
        # contact, deleted and restored.
        lone_id = ctx.stable_id("trash_person", f"{key}:lone")
        restored_id = ctx.stable_id("trash_deal", f"{key}:restored")
        first, last = person_name(rng)
        if await _insert(
            ctx,
            INSERT_PERSON,
            (
                lone_id,
                org_id,
                first,
                last,
                other["id"],
                outreach_status,
                normalize_phone(fiction_phone(rng, mobile=True)),
                other["owner_user_id"],
                ctx.base_date,
                ctx.base_date,
            ),
        ):
            await _insert(
                ctx,
                INSERT_DEAL,
                _deal_params(
                    ctx,
                    rng,
                    stage,
                    deleter,
                    second_position,
                    (restored_id, org_id, other["name"], other["id"], lone_id),
                ),
            )
            await _act_as(ctx, deleter)
            await _set_deleted(ctx, "people", lone_id, deleter, deleted_at)
            await _set_deleted(ctx, "deals", restored_id, deleter, deleted_at)
            await _restore(ctx, "deals", restored_id)
            await _act_as(ctx, None)


SEEDER = Seeder("trash", ("deals", "tasks", "sponsorship", "email_activity"), run)
