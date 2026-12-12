"""The stage transition log (#98): written live by the trigger on deals, rebuilt from the
field history by the backfill with the same rows, idempotent, append-only for the app
role and scoped by organization."""

import uuid

import psycopg
import pytest

from crm.core.db import Database
from crm.dashboard import stage_transitions
from crm.tenant.tx import system_tx
from integration.conftest import AppConnection, HarnessDatabase
from integration.dashboard.funnel_world import World, seeded_org
from integration.tenancy import in_context

pytestmark = pytest.mark.integration


async def scripted(world: World, name: str) -> uuid.UUID:
    """A deal created as the member, moved forward and back, then by the system."""
    deal = await world.deal(name, ["new_lead", "meeting_booked", "quote_sent", "meeting_booked"])
    async with in_context(world.owner, org_id=world.org.id):
        await world.owner.execute(
            "update deals set stage_id = %s where id = %s", (world.stages["lost"]["id"], deal)
        )
        # Not a stage change: nothing logged.
        await world.owner.execute("update deals set name = name || '!' where id = %s", (deal,))
    return deal


async def history_and_log(
    database: HarnessDatabase, org_id: uuid.UUID
) -> tuple[list[stage_transitions.Transition], list[stage_transitions.Transition]]:
    db = Database(database.app_url, max_size=1)
    await db.open()
    try:
        async with system_tx(db, org_id) as conn:
            return (
                await stage_transitions.transitions_from_history(conn),
                await stage_transitions.logged_transitions(conn),
            )
    finally:
        await db.close()


async def run_backfill(database: HarnessDatabase, org_id: uuid.UUID) -> int:
    db = Database(database.app_url, max_size=1)
    await db.open()
    try:
        return (await stage_transitions.backfill(db, [org_id]))[org_id]
    finally:
        await db.close()


async def test_live_logging_matches_the_backfill(
    owner_conn: AppConnection, test_database: HarnessDatabase
) -> None:
    org = await seeded_org(owner_conn, test_database, "Logg AB")
    world = await World(owner_conn, org).load()
    deal = await scripted(world, "Affär")
    history, logged = await history_and_log(test_database, org.id)
    keys = [
        world.stages[k]["id"]
        for k in ("new_lead", "meeting_booked", "quote_sent", "meeting_booked", "lost")
    ]
    assert [(t.from_stage_id, t.to_stage_id) for t in logged] == list(
        zip([None, *keys[:-1]], keys, strict=True)
    )
    assert all(t.deal_id == deal for t in logged)
    # The member's moves carry the member; the system's move none.
    assert [t.changed_by_user_id for t in logged] == [org.member] * 4 + [None]
    # The backfill describes exactly what was logged, and adds nothing.
    assert history == logged
    assert await run_backfill(test_database, org.id) == 0
    assert (await history_and_log(test_database, org.id))[1] == logged


async def test_the_backfill_rebuilds_changes_from_before_the_log(
    owner_conn: AppConnection, test_database: HarnessDatabase
) -> None:
    org = await seeded_org(owner_conn, test_database, "Före AB")
    world = await World(owner_conn, org).load()
    await owner_conn.execute("alter table deals disable trigger deals_log_stage_transition")
    try:
        before = await scripted(world, "Gammal affär")
    finally:
        await owner_conn.execute("alter table deals enable trigger deals_log_stage_transition")
    # A deal from before the log, moved again after it started.
    async with in_context(owner_conn, org_id=org.id, user_id=org.admin):
        await owner_conn.execute(
            "update deals set stage_id = %s where id = %s", (world.stages["won"]["id"], before)
        )
    history, logged = await history_and_log(test_database, org.id)
    assert len(history) == 6 and len(logged) == 1

    assert await run_backfill(test_database, org.id) == 5
    history_after, logged_after = await history_and_log(test_database, org.id)
    assert logged_after == history_after == history
    # Twice: nothing more.
    assert await run_backfill(test_database, org.id) == 0
    assert (await history_and_log(test_database, org.id))[1] == logged_after


async def test_the_app_role_cannot_change_or_remove_transitions(
    owner_conn: AppConnection, app_conn: AppConnection, test_database: HarnessDatabase
) -> None:
    org = await seeded_org(owner_conn, test_database, "Låst AB")
    world = await World(owner_conn, org).load()
    deal = await world.deal("Affär", ["new_lead", "won"])
    for statement in (
        "update deal_stage_transitions set changed_at = now() where deal_id = %s",
        "delete from deal_stage_transitions where deal_id = %s",
    ):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            async with in_context(app_conn, org_id=org.id, user_id=org.owner):
                await app_conn.execute(statement, (deal,))
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        async with in_context(owner_conn, org_id=org.id):
            await owner_conn.execute(
                "delete from deal_stage_transitions where deal_id = %s", (deal,)
            )


async def test_transitions_are_scoped_by_organization(
    owner_conn: AppConnection, app_conn: AppConnection, test_database: HarnessDatabase
) -> None:
    a = await World(owner_conn, await seeded_org(owner_conn, test_database, "A AB")).load()
    b = await World(owner_conn, await seeded_org(owner_conn, test_database, "B AB")).load()
    await a.deal("A:s affär", ["new_lead", "won"])
    b_deal = await b.deal("B:s affär", ["new_lead", "meeting_booked", "won"])
    async with in_context(app_conn, org_id=a.org.id, user_id=a.org.owner):
        cur = await app_conn.execute(
            "select count(*) filter (where deal_id = %s) as b, count(*) as n"
            " from deal_stage_transitions",
            (b_deal,),
        )
        row = await cur.fetchone()
    assert row is not None and (row["b"], row["n"]) == (0, 2)
    # A transition can only be written into the organization of the transaction.
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        async with in_context(app_conn, org_id=a.org.id, user_id=a.org.owner):
            await app_conn.execute(
                "insert into deal_stage_transitions (organization_id, deal_id, to_stage_id)"
                " values (%s, %s, %s)",
                (b.org.id, b_deal, b.stages["won"]["id"]),
            )
    assert await run_backfill(test_database, a.org.id) == 0
    assert len((await history_and_log(test_database, b.org.id))[1]) == 3
