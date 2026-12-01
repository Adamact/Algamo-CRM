"""Shared Kunder building blocks (#35): options, tags, junction links and child events,
per-field conflicts, field metadata, search support and template seeding."""

import asyncio
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx
import pytest
from psycopg import sql

from crm.core.db import Database
from crm.entities.registry import REGISTRY, EntityType, FieldSpec, OrgOptions
from crm.kunder import options as opts
from crm.kunder.conflicts import ConflictError, FieldChange, update_fields
from crm.kunder.tags import create_tag, set_link
from crm.kunder.templates import register_template_part, seed_kunder_defaults
from crm.kunder.timeline_children import (
    ChildEvent,
    Description,
    register_child_timeline_source,
)
from crm.tenant.org_creation import NewOrganization, create_organization
from crm.tenant.tx import Connection, org_tx, system_tx
from integration.conftest import AppConnection, HarnessDatabase
from integration.isolation.schema_checks import table_violations
from integration.tenancy import create_from_template, drop_table, in_context
from integration.test_members import Org, as_user, make_org
from integration.test_tenant_tx import make_ctx

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class World:
    a: Org
    b: Org
    parent: str
    links: str
    db: Database


JUNCTION = """
create table {links} (
    id uuid primary key default gen_random_uuid(),
    organization_id uuid not null references organizations (id) on delete restrict,
    parent_id uuid not null,
    tag_id uuid not null,
    created_at timestamptz not null default now(),
    created_by_user_id uuid references users (id),
    updated_at timestamptz not null default now(),
    updated_by_user_id uuid references users (id),
    deleted_at timestamptz,
    deleted_by_user_id uuid references users (id),
    constraint {links}_organization_id_id_key unique (organization_id, id),
    foreign key (organization_id, parent_id) references {parent} (organization_id, id),
    foreign key (organization_id, tag_id) references tags (organization_id, id)
);
create unique index {links}_pair_key on {links} (organization_id, parent_id, tag_id)
    where deleted_at is null;
create trigger {links}_set_updated_at before update on {links}
    for each row execute function set_updated_at();
select crm_enable_org_rls('{links}');
select crm_track_history('{links}', '{links}');
"""


@pytest.fixture
async def world(owner_conn: AppConnection, test_database: HarnessDatabase) -> AsyncIterator[World]:
    suffix = uuid.uuid4().hex[:8]
    parent, links = f"kparent_{suffix}", f"klinks_{suffix}"
    await create_from_template(owner_conn, parent)
    await owner_conn.execute(
        sql.SQL("alter table {} add column phone text, add column city text").format(
            sql.Identifier(parent)
        )
    )
    await owner_conn.execute("select crm_track_history(%s::regclass, %s)", (parent, parent))
    await owner_conn.execute(JUNCTION.format(links=links, parent=parent).encode())
    REGISTRY.register(
        EntityType(
            entity_type=parent,
            table=parent,
            label_key="entities.tag",
            display_sql="name",
            href_template="/o/{org_slug}/test/{id}",
            fields={
                "name": FieldSpec("fields.tag.name", "text", sortable=True, editable=True),
                "phone": FieldSpec("fields.tag.name", "text", editor="phone", group="g.contact"),
                "city": FieldSpec("fields.tag.name", "text"),
                "stage": FieldSpec(
                    "fields.tag.name", "select", org_options=OrgOptions("company", "stage")
                ),
            },
            soft_deletable=True,
        )
    )
    REGISTRY.register(
        EntityType(
            entity_type=links,
            table=links,
            label_key="entities.tag",
            display_sql="tag_id::text",
            href_template="/o/{org_slug}/test/{id}",
            fields={"tag_id": FieldSpec("fields.tag.name", "text")},
            soft_deletable=True,
        )
    )
    db = Database(test_database.app_url, max_size=4)
    await db.open()
    try:
        yield World(
            await make_org(owner_conn, "Kunder A AB"),
            await make_org(owner_conn, "Kunder B AB"),
            parent,
            links,
            db,
        )
    finally:
        await db.close()
        REGISTRY.unregister(links)
        REGISTRY.unregister(parent)
        await drop_table(owner_conn, links)
        await drop_table(owner_conn, parent)


async def insert_parent(owner: AppConnection, world: World, org: Org, name: str) -> uuid.UUID:
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            sql.SQL(
                "insert into {} (organization_id, name, phone, city) values (%s, %s, %s, %s)"
                " returning id"
            ).format(sql.Identifier(world.parent)),
            (org.id, name, "08-4650 04 17", "Malmö"),
        )
        row = await cur.fetchone()
    assert row is not None
    record: uuid.UUID = row["id"]
    return record


# --- schema ----------------------------------------------------------------------------


async def test_kunder_tables_and_a_junction_table_pass_the_isolation_schema_checks(
    owner_conn: AppConnection, world: World
) -> None:
    for table in ("field_options", "tags", world.links):
        assert await table_violations(owner_conn, "public", table) == [], table


async def test_swedish_collation_and_accent_insensitive_search(owner_conn: AppConnection) -> None:
    cur = await owner_conn.execute(
        "select n from unnest(array['Örebro', 'Zinkgruvan', 'Ängelholm', 'Åre', 'Arboga']) n"
        ' order by n collate "sv-SE-x-icu"'
    )
    assert [r["n"] for r in await cur.fetchall()] == [
        "Arboga",
        "Zinkgruvan",
        "Åre",
        "Ängelholm",
        "Örebro",
    ]
    cur = await owner_conn.execute(
        "select f_unaccent(lower('Malmö')) like '%%' || f_unaccent(lower('malmo')) || '%%' as hit,"
        " provolatile from pg_proc where proname = 'f_unaccent'"
    )
    assert await cur.fetchone() == {"hit": True, "provolatile": "i"}


# --- options ---------------------------------------------------------------------------

STAGES = [opts.OptionSeed("lead", "Lead", is_default=True), opts.OptionSeed("won", "Vunnen")]


async def test_options_never_cross_organizations(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    for org, label in ((world.a, "Lead A"), (world.b, "Lead B")):
        async with system_tx(world.db, org.id) as conn:
            await opts.seed_options(
                conn, org.id, "company", "stage", [opts.OptionSeed("lead", label)]
            )

    # RLS alone: no organization filter in the query.
    async with org_tx(make_ctx(world.db, world.a.id, world.a.member)) as conn:
        cur = await conn.execute("select label from field_options")
        assert [r["label"] for r in await cur.fetchall()] == ["Lead A"]
        assert [
            o["label"] for o in await opts.get_options(conn, world.a.id, "company", "stage")
        ] == ["Lead A"]
    await as_user(app_conn, client, world.b.reader)
    response = await client.get(
        f"/api/o/{world.b.slug}/field-options", params={"object_type": "company"}
    )
    assert [o["label"] for o in response.json()["fields"]["stage"]] == ["Lead B"]


async def test_seeding_options_is_idempotent_and_assert_active_option(world: World) -> None:
    async with system_tx(world.db, world.a.id) as conn:
        assert await opts.seed_options(conn, world.a.id, "deal", "stage", STAGES) == 2
        await conn.execute(
            "update field_options set is_active = false where organization_id = %s"
            " and value = 'won'",
            (world.a.id,),
        )
        opts.forget(conn)
        assert await opts.seed_options(conn, world.a.id, "deal", "stage", STAGES) == 0
        await opts.assert_active_option(conn, world.a.id, "deal", "stage", "lead")
        await opts.assert_active_option(conn, world.a.id, "deal", "stage", None)
        for bad in ("won", "okänd"):
            with pytest.raises(Exception) as caught:
                await opts.assert_active_option(conn, world.a.id, "deal", "stage", bad)
            assert getattr(caught.value, "code", None) == "invalid_option"


# --- tags and junction links -------------------------------------------------------------


async def test_tags_are_per_organization_and_creating_ignores_a_supplied_org(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    created = await client.post(
        f"/api/o/{world.a.slug}/tags",
        json={"name": "Grossist", "organization_id": str(world.b.id)},
    )
    again = await client.post(f"/api/o/{world.a.slug}/tags", json={"name": "  grossist "})

    assert (created.status_code, again.status_code) == (201, 200)
    assert again.json()["tag"]["id"] == created.json()["tag"]["id"]
    async with in_context(owner_conn, org_id=world.b.id):
        cur = await owner_conn.execute(
            "select count(*) as n from tags where organization_id = %s", (world.b.id,)
        )
        assert await cur.fetchone() == {"n": 0}
    await as_user(app_conn, client, world.b.member)
    assert (await client.get(f"/api/o/{world.b.slug}/tags")).json() == {"tags": []}


async def test_a_reader_cannot_create_tags(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.reader)

    response = await client.post(f"/api/o/{world.a.slug}/tags", json={"name": "Läsartagg"})

    assert response.status_code == 403
    async with in_context(owner_conn, org_id=world.a.id):
        cur = await owner_conn.execute("select count(*) as n from tags where name = 'Läsartagg'")
        assert await cur.fetchone() == {"n": 0}


async def tag_name(conn: Connection, event: ChildEvent) -> Description | None:
    cur = await conn.execute("select name from tags where id = %s", (event.child["tag_id"],))
    row = await cur.fetchone()
    keys = {"created": "kunder.child.tagAdded", "deleted": "kunder.child.tagRemoved"}
    if row is None or event.action not in keys:
        return None
    return Description(keys[event.action], {"tag": row["name"]})


async def test_tag_links_are_soft_deleted_restored_and_shown_on_the_parent(
    client: httpx.AsyncClient, app_conn: AppConnection, owner_conn: AppConnection, world: World
) -> None:
    unregister = register_child_timeline_source(world.links, world.parent, "parent_id", tag_name)
    try:
        parent = await insert_parent(owner_conn, world, world.a, "Föräldern AB")
        other = await insert_parent(owner_conn, world, world.b, "Föräldern AB")
        ctx = make_ctx(world.db, world.a.id, world.a.member)
        async with org_tx(ctx) as conn:
            tag, _ = await create_tag(conn, ctx, "Grossist")
            assert await set_link(
                conn, ctx, world.links, "parent_id", parent, tag["id"], present=True
            )
            assert not await set_link(
                conn, ctx, world.links, "parent_id", parent, tag["id"], present=True
            )
        async with org_tx(ctx) as conn:
            assert await set_link(
                conn, ctx, world.links, "parent_id", parent, tag["id"], present=False
            )
        async with org_tx(ctx) as conn:
            assert await set_link(
                conn, ctx, world.links, "parent_id", parent, tag["id"], present=True
            )
        ctx_b = make_ctx(world.db, world.b.id, world.b.member)
        async with org_tx(ctx_b) as conn:
            tag_b, _ = await create_tag(conn, ctx_b, "Grossist")
            await set_link(conn, ctx_b, world.links, "parent_id", other, tag_b["id"], present=True)

        async with in_context(owner_conn, org_id=world.a.id):
            cur = await owner_conn.execute(
                sql.SQL("select count(*) as n from {} where parent_id = %s").format(
                    sql.Identifier(world.links)
                ),
                (parent,),
            )
            assert await cur.fetchone() == {"n": 1}  # restored, not a second row
        await as_user(app_conn, client, world.a.member)
        timeline = await client.get(f"/api/o/{world.a.slug}/timeline/{world.parent}/{parent}")
        children = [i for i in timeline.json()["items"] if i["kind"] == "child"]
        assert [(c["payload"]["action"], c["payload"]["message_key"]) for c in children] == [
            ("deleted", "kunder.child.tagRemoved"),
            ("created", "kunder.child.tagAdded"),
        ]
        assert all(c["payload"]["params"] == {"tag": "Grossist"} for c in children)
        assert children[0]["actor"]["name"]
    finally:
        unregister()


# --- per-field conflicts ---------------------------------------------------------------


async def test_different_fields_do_not_conflict_but_the_same_field_does(
    owner_conn: AppConnection, world: World
) -> None:
    record = await insert_parent(owner_conn, world, world.a, "Konflikt AB")
    member = make_ctx(world.db, world.a.id, world.a.member)
    admin = make_ctx(world.db, world.a.id, world.a.admin)

    async def edit(ctx, field: str, expected: str, new: str) -> object:  # type: ignore[no-untyped-def]
        async with org_tx(ctx) as conn:
            return await update_fields(
                conn, ctx, world.parent, record, [FieldChange(field, expected, new)]
            )

    results = await asyncio.gather(
        edit(member, "phone", "08-4650 04 17", "08-4650 04 99"),
        edit(admin, "city", "Malmö", "Göteborg"),
    )
    assert all(isinstance(r, dict) for r in results)
    with pytest.raises(ConflictError) as caught:
        await edit(admin, "phone", "08-4650 04 17", "08-4650 04 00")

    assert caught.value.status == 409
    assert caught.value.details["field"] == "phone"
    assert caught.value.details["current_value"] == "08-4650 04 99"
    assert caught.value.details["changed_by"]
    async with in_context(owner_conn, org_id=world.a.id):
        cur = await owner_conn.execute(
            sql.SQL("select phone, city from {} where id = %s").format(
                sql.Identifier(world.parent)
            ),
            (record,),
        )
        assert await cur.fetchone() == {"phone": "08-4650 04 99", "city": "Göteborg"}
        cur = await owner_conn.execute(
            "select field from record_events where entity_id = %s and action = 'updated'"
            " order by field",
            (record,),
        )
        assert [r["field"] for r in await cur.fetchall()] == ["city", "phone"]


# --- field metadata ----------------------------------------------------------------------


async def test_meta_lists_fields_with_this_organizations_options(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    for org, label in ((world.a, "Kall"), (world.b, "Het")):
        async with system_tx(world.db, org.id) as conn:
            await opts.seed_options(
                conn, org.id, "company", "stage", [opts.OptionSeed("lead", label)]
            )
    await as_user(app_conn, client, world.b.reader)

    meta = (await client.get(f"/api/o/{world.b.slug}/meta/{world.parent}")).json()
    entities = (await client.get(f"/api/o/{world.b.slug}/meta/entities")).json()

    fields = {f["name"]: f for f in meta["fields"]}
    assert fields["phone"]["editor"] == "phone" and fields["phone"]["group_key"] == "g.contact"
    assert fields["name"]["sortable"] and fields["name"]["editable"]
    assert [o["label"] for o in fields["stage"]["options"]] == ["Het"]
    [mine] = [e for e in entities["entities"] if e["entity_type"] == world.parent]
    assert mine["fields"]["stage"]["option_labels"] == {"lead": "Het"}
    unknown = await client.get(f"/api/o/{world.b.slug}/meta/finns_inte")
    assert unknown.status_code == 404


# --- templates ---------------------------------------------------------------------------


async def sponsorship_levels(conn: Connection, org_id: uuid.UUID) -> None:
    await opts.seed_options(
        conn,
        org_id,
        "deal",
        "level",
        [opts.OptionSeed("guld", "Guld"), opts.OptionSeed("silver", "Silver")],
    )


async def test_seeding_twice_creates_no_duplicates_and_history_says_system(
    owner_conn: AppConnection, world: World
) -> None:
    unregister = register_template_part("sponsorship", sponsorship_levels)
    try:
        for _ in range(2):
            async with system_tx(world.db, world.a.id) as conn:
                await seed_kunder_defaults(conn, world.a.id, "sponsorship")
    finally:
        unregister()

    async with in_context(owner_conn, org_id=world.a.id):
        cur = await owner_conn.execute(
            "select o.value, e.actor_type, e.actor_user_id from field_options o"
            " join record_events e on e.entity_id = o.id and e.action = 'created'"
            " where o.organization_id = %s and o.field_key = 'level' order by o.position",
            (world.a.id,),
        )
        rows = await cur.fetchall()
    assert [(r["value"], r["actor_type"], r["actor_user_id"]) for r in rows] == [
        ("guld", "system", None),
        ("silver", "system", None),
    ]


async def test_creating_a_sponsorship_organization_seeds_its_template(
    owner_conn: AppConnection, world: World
) -> None:
    unregister = register_template_part("sponsorship", sponsorship_levels)
    try:
        created = await create_organization(
            world.db,
            NewOrganization(
                name="Ny Sponsorförening",
                slug=f"sponsor-{uuid.uuid4().hex[:8]}",
                kind="association",
                template="sponsorship",
                owner_email="ny.agare@example.com",
            ),
            admin_user_id=None,
        )
    finally:
        unregister()

    async with in_context(owner_conn, org_id=created.id):
        cur = await owner_conn.execute(
            "select value from field_options where organization_id = %s and field_key = 'level'"
            " order by position",
            (created.id,),
        )
        assert [r["value"] for r in await cur.fetchall()] == ["guld", "silver"]
        cur = await owner_conn.execute(
            "select actor_type from audit_log where organization_id = %s"
            " and action = 'org.created'",
            (created.id,),
        )
        # The creator's actor is restored after seeding.
        assert [r["actor_type"] for r in await cur.fetchall()] == ["system"]


def test_the_cli_seeds_an_existing_organization(
    test_database: HarnessDatabase,
    world: World,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from crm import cli
    from crm.core.config import get_settings

    monkeypatch.setenv("DATABASE_URL", test_database.app_url)
    get_settings.cache_clear()
    unregister = register_template_part("sponsorship", sponsorship_levels)
    try:
        assert cli.main(["kunder-seed", "--org", world.b.slug, "--template", "sponsorship"]) == 0
        assert cli.main(["kunder-seed", "--org", "finns-inte", "--template", "empty"]) == 1
    finally:
        unregister()
        get_settings.cache_clear()

    assert "Seeded Kunder B AB with the sponsorship template." in capsys.readouterr().out
