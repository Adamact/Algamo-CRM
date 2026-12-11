"""Offboarding an organization (#118): the export rule, read-only grace period, cancel,
the purge leaving zero rows of the organization and every other organization untouched,
the tombstone, journal and audit holding no personal data, and replay after a restore."""

import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi import FastAPI
from psycopg.rows import dict_row

from crm.core import clock
from crm.core.config import Settings, get_settings
from crm.core.db import Database
from crm.core.db_tables import GLOBAL_TABLES
from crm.gdpr import journal, replay
from crm.kunder.templates import seed_kunder_defaults
from crm.tenant import offboarding
from crm.tenant.tx import system_tx
from integration.conftest import ADMIN_URL, AppConnection, HarnessDatabase, url_for
from integration.tenancy import add_member, create_org, create_user, in_context

from .conftest import ClientFactory
from .fixtures import IsolationFixtures

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def journal_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "gdpr-journal"
    monkeypatch.setenv("GDPR_JOURNAL_DIR", str(directory))
    get_settings.cache_clear()
    return directory


@pytest.fixture
def settings(journal_dir: Path) -> Settings:
    return get_settings()


@pytest.fixture
async def db(test_database: HarnessDatabase) -> AsyncIterator[Database]:
    database = Database(test_database.app_url, max_size=2)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


async def org_tables(owner: AppConnection) -> list[str]:
    cur = await owner.execute(
        "select table_name from information_schema.columns where table_schema = 'public'"
        " and column_name = 'organization_id' order by 1"
    )
    return [row["table_name"] for row in await cur.fetchall()]


async def counts(owner: AppConnection, org_id: uuid.UUID) -> dict[str, int]:
    """Rows per organization-scoped table, read as crm_owner in the organization's context
    (the org_isolation policies) plus the organization row itself."""
    result: dict[str, int] = {}
    async with in_context(owner, org_id=org_id):
        for table in await org_tables(owner):
            cur = await owner.execute(
                f"select count(*) as n from {table} where organization_id = %s",  # noqa: S608
                (org_id,),
            )
            row = await cur.fetchone()
            assert row is not None
            result[table] = row["n"]
        cur = await owner.execute(
            "select count(*) as n from organizations where id = %s", (org_id,)
        )
        row = await cur.fetchone()
        assert row is not None
        result["organizations"] = row["n"]
    return result


async def due_now(owner: AppConnection, org_id: uuid.UUID) -> None:
    """Skip the 30 days: the grace period ends now."""
    async with in_context(owner, org_id=org_id):
        await owner.execute(
            "update organizations set offboarding_scheduled_at = now() - interval '1 second'"
            " where id = %s",
            (org_id,),
        )


def platform_audit(database: str, action: str) -> list[dict[str, Any]]:
    # Platform rows (no organization) are hidden by RLS from crm_owner too.
    with psycopg.connect(url_for(ADMIN_URL, database), row_factory=dict_row) as conn:
        return conn.execute(
            "select metadata from audit_log where organization_id is null and action = %s",
            (action,),
        ).fetchall()


async def audit_rows(owner: AppConnection, org_id: uuid.UUID, action: str) -> list[Any]:
    async with in_context(owner, org_id=org_id):
        cur = await owner.execute(
            "select metadata, actor_type from audit_log where action = %s"
            " and organization_id is not distinct from %s",
            (action, org_id),
        )
        return list(await cur.fetchall())


# --- starting -------------------------------------------------------------------------------


async def test_offboarding_needs_a_recent_export_or_a_waiver(
    owner_conn: AppConnection, db: Database
) -> None:
    org = await create_org(owner_conn, "Avslut AB", f"avslut-{uuid.uuid4().hex[:8]}")
    await add_member(owner_conn, org, await create_user(owner_conn), role="owner")

    with pytest.raises(offboarding.OffboardingError, match="export"):
        await offboarding.start(db, org, operator="ops", waiver=None)
    # The full export of #64 (its audit action, written here directly).
    async with in_context(owner_conn, org_id=org):
        await owner_conn.execute(
            "insert into audit_log (organization_id, actor_type, action, outcome, metadata)"
            " values (%s, 'user', 'export.backup', 'success', '{}')",
            (org,),
        )
    # An export older than 30 days does not count.
    with (
        clock.freeze(clock.now() + timedelta(days=31)),
        pytest.raises(offboarding.OffboardingError, match="export"),
    ):
        await offboarding.start(db, org, operator="ops", waiver=None)

    started = await offboarding.start(db, org, operator="ops", waiver=None)

    assert started.export_at is not None
    assert started.memberships_ended == 1
    with pytest.raises(offboarding.OffboardingError, match="Already"):
        await offboarding.start(db, org, operator="ops", waiver="igen")


async def test_no_route_lets_an_organization_offboard_itself(app: FastAPI) -> None:
    paths = [getattr(route, "path", "") for route in app.routes]
    assert not [p for p in paths if "offboard" in p or "purge" in p]


async def test_the_grace_period_is_read_only_and_cancelling_restores_access(
    owner_conn: AppConnection, db: Database, client_as: ClientFactory, app: FastAPI
) -> None:
    slug = f"avslut-{uuid.uuid4().hex[:8]}"
    org = await create_org(owner_conn, "Avslut AB", slug)
    owner, member = await create_user(owner_conn), await create_user(owner_conn)
    await add_member(owner_conn, org, owner, role="owner")
    await add_member(owner_conn, org, member, role="admin")
    async with system_tx(db, org) as conn:
        await seed_kunder_defaults(conn, org, "sales_b2b")
    member_client = await client_as(member)

    started = await offboarding.start(db, org, operator="ops", waiver="Kunden har sin data")

    assert started.memberships_ended == 2
    # Members are out (their sessions ended with their last organization).
    assert (await member_client.get(f"/api/o/{slug}/context")).status_code == 401
    # Remaining access (here a membership the operator adds) reads, but cannot write.
    operator = await create_user(owner_conn)
    await add_member(owner_conn, org, operator, role="owner")
    client = await client_as(operator)
    client.headers["Origin"] = app.state.settings.app_base_url
    context = await client.get(f"/api/o/{slug}/context")
    assert context.status_code == 200
    assert context.json()["organization"]["offboarding_scheduled_at"] == (
        started.scheduled_at.isoformat()
    )
    refused = await client.post(f"/api/o/{slug}/companies", json={"name": "Nytt AB"})
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "org_offboarding"
    assert refused.json()["error"]["scheduled_at"] == started.scheduled_at.isoformat()

    restored = await offboarding.cancel(db, org)

    assert restored == 2
    async with in_context(owner_conn, org_id=org):
        cur = await owner_conn.execute(
            "select user_id, role, status from memberships where organization_id = %s"
            " and user_id = any(%s) order by role",
            (org, [owner, member]),
        )
        assert [(r["user_id"], r["role"], r["status"]) for r in await cur.fetchall()] == [
            (member, "admin", "active"),
            (owner, "owner", "active"),
        ]
        cur = await owner_conn.execute(
            "select field from record_events where organization_id = %s"
            " and entity_type = 'organization' and action = 'updated' and field is not null",
            (org,),
        )
        changed = [r["field"] for r in await cur.fetchall()]
    assert changed.count("status") == 2 and "offboarding_scheduled_at" in changed
    created = await client.post(f"/api/o/{slug}/companies", json={"name": "Nytt AB"})
    assert created.status_code == 201
    assert len(await audit_rows(owner_conn, org, "org.offboarding_started")) == 1
    cancelled = await audit_rows(owner_conn, org, "org.offboarding_cancelled")
    assert [r["metadata"]["memberships_restored"] for r in cancelled] == [2]
    with pytest.raises(offboarding.OffboardingError, match="not offboarding"):
        await offboarding.cancel(db, org)


# --- the purge ------------------------------------------------------------------------------


async def test_the_purge_leaves_nothing_of_the_organization_and_spares_the_others(
    owner_conn: AppConnection,
    db: Database,
    settings: Settings,
    iso: IsolationFixtures,
    client_as: ClientFactory,
    journal_dir: Path,
    test_database: HarnessDatabase,
) -> None:
    # A third organization next to the isolation pair.
    third = await create_org(owner_conn, "Tredje AB", f"tredje-{uuid.uuid4().hex[:8]}")
    await add_member(owner_conn, third, await create_user(owner_conn), role="owner")
    async with system_tx(db, third) as conn:
        await seed_kunder_defaults(conn, third, "sales_b2b")
    target = iso.a.org_id
    before = await counts(owner_conn, target)
    assert sum(before.values()) > 50
    others = {org: await counts(owner_conn, org) for org in (iso.b.org_id, third)}
    # ab_admin is in A and B; a_member only in A.
    both = await client_as(iso.users["ab_admin"])
    only_a = await client_as(iso.users["a_member"])

    await offboarding.start(db, target, operator="ops", waiver="Testavslut")
    # Not yet due: the job leaves it alone.
    assert await offboarding.run_purge(db, settings) == {"organizations": 0, "rows": 0}
    await due_now(owner_conn, target)
    result = await offboarding.run_purge(db, settings)

    after = await counts(owner_conn, target)
    assert {table: n for table, n in after.items() if n} == {}
    assert result["organizations"] == 1
    for org, expected in others.items():
        assert await counts(owner_conn, org) == expected
    assert (await both.get(f"/api/o/{iso.b.slug}/context")).status_code == 200
    assert (await only_a.get(f"/api/o/{iso.b.slug}/context")).status_code in (401, 404)

    # The tombstone: ids, a hash, dates, the operator's label, counts. No name.
    cur = await owner_conn.execute(
        "select * from org_offboarding_log where purged_org_id = %s", (target,)
    )
    tombstone = await cur.fetchone()
    assert tombstone is not None
    assert tombstone["org_name_sha256"] == offboarding.name_hash(iso.a.name)
    assert tombstone["purged_at"] is not None and tombstone["journaled_at"] is not None
    assert sum(tombstone["counts"].values()) == result["rows"] >= sum(before.values()) - 1
    assert iso.a.name not in str(dict(tombstone))
    purged = platform_audit(test_database.name, "org.purged")
    assert [r["metadata"]["purged_org_id"] for r in purged].count(str(target)) == 1
    assert [e.org_id for e in journal.read_org_purges(journal_dir)] == [target]
    page = offboarding.certificate_html(await offboarding.certificate_row(db, target))
    assert "Intyg om radering" in page and str(target) in page and iso.a.name not in page


async def test_the_purge_functions_refuse_an_organization_that_is_not_due(
    owner_conn: AppConnection, db: Database, app_conn: AppConnection
) -> None:
    org = await create_org(owner_conn, "Aktiv AB", f"aktiv-{uuid.uuid4().hex[:8]}")
    await add_member(owner_conn, org, await create_user(owner_conn), role="owner")
    for call in (
        "select crm_purge_org_batch(%s, 'memberships'::regclass, 10)",
        "select crm_purge_org_finish(%s)",
    ):
        with pytest.raises(Exception, match="not offboarding past its date"):
            async with app_conn.transaction():
                await app_conn.execute(call, (org,))
    # crm_app still cannot delete directly.
    with pytest.raises(Exception, match=r"permission denied|hard delete"):
        async with app_conn.transaction():
            await app_conn.execute("delete from memberships where organization_id = %s", (org,))


def test_every_org_table_is_known_to_the_purge() -> None:
    assert "org_offboarding_log" in GLOBAL_TABLES


async def test_every_org_scoped_table_lets_only_the_purge_delete(owner_conn: AppConnection) -> None:
    cur = await owner_conn.execute(
        """
        select c.relname from pg_class c
        join pg_namespace n on n.oid = c.relnamespace and n.nspname = 'public'
        where c.relkind = 'r' and c.relrowsecurity
          and exists (select 1 from pg_attribute a where a.attrelid = c.oid
                      and a.attname = 'organization_id' and not a.attisdropped)
          and not exists (select 1 from pg_policy p where p.polrelid = c.oid
                          and p.polname = 'org_purge')
        """
    )
    assert [row["relname"] for row in await cur.fetchall()] == []


# --- replay after a restore ---------------------------------------------------------------


async def test_replay_deletes_an_offboarded_organization_a_restore_brought_back(
    owner_conn: AppConnection, db: Database, settings: Settings, journal_dir: Path
) -> None:
    org = await create_org(owner_conn, "Borta AB", f"borta-{uuid.uuid4().hex[:8]}")
    user = await create_user(owner_conn)
    await add_member(owner_conn, org, user, role="owner")
    await offboarding.start(db, org, operator="ops", waiver="Test")
    await due_now(owner_conn, org)
    since = clock.now() - timedelta(minutes=1)
    await offboarding.purge_org(db, settings, org)

    # The restore: an older backup brings the organization back, without the tombstone.
    async with in_context(owner_conn, org_id=org):
        await owner_conn.execute(
            "insert into organizations (id, name, slug) values (%s, 'Borta AB', %s)",
            (org, f"borta-{uuid.uuid4().hex[:8]}"),
        )
    await add_member(owner_conn, org, user, role="owner")
    assert (await counts(owner_conn, org))["memberships"] == 1

    report = await replay.replay(db, settings, since)

    assert report.organizations_purged == 1
    assert {t: n for t, n in (await counts(owner_conn, org)).items() if n} == {}
    # Once is enough: a second replay finds no organization.
    assert (await replay.replay(db, settings, since)).organizations_purged == 0
