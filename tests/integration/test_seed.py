"""`crm db-seed` against this worker's database (it truncates it: the tests in a worker run
one after another, and each integration test creates the rows it needs)."""

import hashlib
import json
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI

from crm import cli
from crm.core.config import get_settings
from crm.fictional import has_swedish_letter, is_reserved_domain
from crm.main import create_app
from crm.security.csrf import CSRF_HEADER
from crm.security.keyring import Keyring
from crm.seed import runner
from crm.seed.verify import verify_cross_org

from .conftest import AppConnection, HarnessDatabase
from .tenancy import in_context

pytestmark = pytest.mark.integration


@pytest.fixture
def target(test_database: HarnessDatabase) -> runner.SeedTarget:
    return runner.SeedTarget(conninfo=test_database.owner_url, password=runner.DEV_SEED_PASSWORD)


async def _seed(target: runner.SeedTarget, **kwargs: Any) -> runner.SeedResult:
    return await runner.run_seed(target, **{"reset": True, **kwargs})


async def _export(conn: AppConnection) -> dict[str, list[dict[str, Any]]]:
    """A stable export of everything the seed writes (no password hashes: argon2 salts)."""
    async with conn.transaction():
        cur = await conn.execute(
            "select id, email, display_name, locale, is_active, created_at,"
            " last_active_organization_id from users order by id"
        )
        users = await cur.fetchall()
        cur = await conn.execute("select * from organizations order by id")
        orgs = await cur.fetchall()
        memberships: list[dict[str, Any]] = []
        for org in orgs:
            # FORCE row-level security binds the owner too: read per organization.
            await conn.execute("select set_config('app.org_id', %s, true)", (str(org["id"]),))
            cur = await conn.execute("select * from memberships order by id")
            memberships += await cur.fetchall()
    return {"users": users, "organizations": orgs, "memberships": memberships}


def _digest(export: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(export, default=str, sort_keys=True).encode()).hexdigest()


async def test_small_seed_creates_the_documented_data(
    target: runner.SeedTarget, owner_conn: AppConnection
) -> None:
    started = time.monotonic()
    result = await _seed(target, size="small")
    assert time.monotonic() - started < 30

    data = await _export(owner_conn)
    assert len(data["organizations"]) == 3
    assert len(data["users"]) == 10
    active = [m for m in data["memberships"] if m["status"] == "active"]
    per_user: dict[Any, int] = {}
    for m in active:
        per_user[m["user_id"]] = per_user.get(m["user_id"], 0) + 1
    assert sorted(per_user.values()).count(2) == 1
    partner = next(o for o in data["organizations"] if o["name"] == "Demo Partnerförening")
    ended = [
        m
        for m in data["memberships"]
        if m["organization_id"] == partner["id"] and m["status"] == "deactivated"
    ]
    assert len(ended) == 2
    assert all(m["deactivated_at"] and m["previous_role"] for m in ended)
    for org in data["organizations"]:
        roles = {m["role"] for m in active if m["organization_id"] == org["id"]}
        assert roles & {"owner", "admin"}, org["name"]
    # Fictional (R2): reserved domains, å/ä/ö names, ASCII email local parts.
    assert all(is_reserved_domain(u["email"].split("@")[1]) for u in data["users"])
    assert all(u["email"].isascii() for u in data["users"])
    assert sum(has_swedish_letter(u["display_name"]) for u in data["users"]) >= 3
    assert len(result.users) == 11  # memberships listed for the summary


async def test_reset_keeps_the_tables_migrations_fill(
    target: runner.SeedTarget, owner_conn: AppConnection
) -> None:
    # A seed reset must not empty gdpr_erasable_tables: GDPR erasure would then refuse
    # every table (and erasure tests later in this worker would fail).
    cur = await owner_conn.execute("select table_name from gdpr_erasable_tables order by 1")
    before = await cur.fetchall()
    assert before

    await _seed(target, size="small")

    cur = await owner_conn.execute("select table_name from gdpr_erasable_tables order by 1")
    assert await cur.fetchall() == before


async def test_same_seed_gives_identical_rows(
    target: runner.SeedTarget, owner_conn: AppConnection
) -> None:
    await _seed(target, seed=42)
    first = _digest(await _export(owner_conn))
    await _seed(target, seed=42)
    second = _digest(await _export(owner_conn))
    await _seed(target, seed=7)
    other = _digest(await _export(owner_conn))

    assert first == second
    assert other != first


async def test_rerun_without_reset_changes_nothing(
    target: runner.SeedTarget, owner_conn: AppConnection
) -> None:
    await _seed(target)
    before = _digest(await _export(owner_conn))
    await runner.run_seed(target, reset=False)

    assert _digest(await _export(owner_conn)) == before


TRASHED = (("companies", "company"), ("people", "person"), ("deals", "deal"), ("tasks", "task"))


async def _count_trash_events(conn: AppConnection, org_ids: list[Any]) -> int:
    total = 0
    async with conn.transaction():
        for org_id in org_ids:
            await conn.execute("select set_config('app.org_id', %s, true)", (str(org_id),))
            cur = await conn.execute(
                "select count(*) as n from record_events where action in ('deleted', 'restored')"
            )
            row = await cur.fetchone()
            total += row["n"] if row else 0
    return total


async def test_seed_covers_every_stage_and_fills_the_papperskorg(
    target: runner.SeedTarget, owner_conn: AppConnection
) -> None:
    """#260: no empty stage, and soft-deleted records with history in every organization."""
    await _seed(target, size="small")
    cur = await owner_conn.execute("select id, name from organizations order by name")
    orgs = await cur.fetchall()
    assert len(orgs) == 3

    async with owner_conn.transaction():
        for org in orgs:
            await owner_conn.execute("select set_config('app.org_id', %s, true)", (str(org["id"]),))
            cur = await owner_conn.execute(
                "select s.name from pipeline_stages s join pipelines p on p.id = s.pipeline_id"
                " where p.deleted_at is null and s.deleted_at is null and not exists"
                " (select 1 from deals d where d.stage_id = s.id and d.deleted_at is null)"
            )
            assert await cur.fetchall() == [], f"{org['name']}: stages without a deal"

            for table, entity_type in TRASHED:
                cur = await owner_conn.execute(
                    f"select id, deleted_by_user_id from {table}"  # noqa: S608 - fixed names
                    " where deleted_at is not null"
                )
                deleted = await cur.fetchall()
                assert deleted, f"{org['name']}: no deleted {table}"
                for row in deleted:
                    # Deleted by a member, who is also the history's actor.
                    cur = await owner_conn.execute(
                        "select actor_type, actor_user_id, source from record_events"
                        " where entity_type = %s and entity_id = %s and action = 'deleted'",
                        (entity_type, row["id"]),
                    )
                    events = await cur.fetchall()
                    assert len(events) == 1, (table, row["id"])
                    assert events[0]["actor_type"] == "user"
                    assert events[0]["actor_user_id"] == row["deleted_by_user_id"]
                    assert events[0]["source"] == "seed"

            # A deal that was deleted and restored: active, with all three events.
            cur = await owner_conn.execute(
                "select d.id, array_agg(distinct e.action) as actions"
                " from deals d join record_events e"
                " on e.entity_type = 'deal' and e.entity_id = d.id"
                " where d.deleted_at is null"
                " group by d.id having bool_or(e.action = 'restored')"
            )
            restored = await cur.fetchall()
            assert len(restored) == 1, org["name"]
            assert {"created", "deleted", "restored"} <= set(restored[0]["actions"])

    # Re-running without --reset deletes and restores nothing again.
    org_ids = [org["id"] for org in orgs]
    before = await _count_trash_events(owner_conn, org_ids)
    await runner.run_seed(target, reset=False)
    assert await _count_trash_events(owner_conn, org_ids) == before


async def test_verify_cross_org_finds_a_mismatched_row(
    target: runner.SeedTarget, owner_conn: AppConnection
) -> None:
    await _seed(target)
    cur = await owner_conn.execute("select id from organizations order by name limit 2")
    org_a, org_b = (row["id"] for row in await cur.fetchall())
    await owner_conn.execute(
        """
        create table xo_parent (id int primary key, organization_id uuid not null);
        create table xo_child (
            id int primary key,
            organization_id uuid not null,
            parent_id int references xo_parent (id)
        );
        """
    )
    try:
        await owner_conn.execute("insert into xo_parent values (1, %s), (2, %s)", (org_a, org_b))
        await owner_conn.execute("insert into xo_child values (1, %s, 1)", (org_a,))
        async with owner_conn.transaction():
            assert await verify_cross_org(owner_conn) == {}

        await owner_conn.execute("insert into xo_child values (2, %s, 2)", (org_a,))
        async with owner_conn.transaction():
            assert await verify_cross_org(owner_conn) == {"xo_child.xo_child_parent_id_fkey": 1}

        # Under FORCE row-level security (the real org-scoped tables) it still shows.
        await owner_conn.execute("select crm_enable_org_rls('xo_parent')")
        await owner_conn.execute("select crm_enable_org_rls('xo_child')")
        async with owner_conn.transaction():
            assert await verify_cross_org(owner_conn) == {"xo_child.xo_child_parent_id_fkey": 1}
    finally:
        await owner_conn.execute("drop table xo_child; drop table xo_parent")


@pytest.fixture
async def login_app(
    test_database: HarnessDatabase, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[FastAPI]:
    monkeypatch.setenv("DATABASE_URL", test_database.app_url)
    monkeypatch.setenv("ENABLE_TEST_LOGIN", "true")
    get_settings.cache_clear()
    application = create_app()
    async with application.router.lifespan_context(application):
        yield application


async def test_seeded_users_can_sign_in(target: runner.SeedTarget, login_app: FastAPI) -> None:
    await _seed(target)
    transport = httpx.ASGITransport(app=login_app)
    base = "http://localhost:5173"
    async with httpx.AsyncClient(headers=CSRF_HEADER, transport=transport, base_url=base) as client:
        # The user in two organizations, through test login.
        response = await client.post(
            "/api/test/login",
            json={"email": "jorgen.alvstrom@demo-programvara.example"},
            headers={"origin": base},
        )
        assert response.status_code == 204
        session = await client.get("/api/auth/session")
        assert session.json()["user"]["display_name"] == "Jörgen Älvström"
    async with httpx.AsyncClient(headers=CSRF_HEADER, transport=transport, base_url=base) as client:
        response = await client.post(
            "/api/auth/login",
            json={"email": "asa.ohman@demo-programvara.example", "password": target.password},
            headers={"origin": base},
        )
        assert response.status_code == 204


def test_cli_seeds_and_prints_the_logins(
    test_database: HarnessDatabase,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("MIGRATION_DATABASE_URL", test_database.owner_url)
    get_settings.cache_clear()

    assert cli.main(["db-seed", "--reset", "--size", "small", "--seed", "42"]) == 0

    out = capsys.readouterr().out
    assert "Demo Partnerförening" in out
    assert "jorgen.alvstrom@demo-programvara.example" in out
    assert "(former member)" in out


# --- fake-provider tokens for the seeded mailboxes (#346) ------------------------------


async def _credential_count(owner_conn: AppConnection) -> int:
    async with owner_conn.transaction():
        cur = await owner_conn.execute("select count(*) as n from mail_account_credentials")
        row = await cur.fetchone()
    assert row is not None
    return int(row["n"])


def test_only_the_fake_provider_with_keys_gives_the_seed_a_keyring(
    test_database: HarnessDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MIGRATION_DATABASE_URL", test_database.owner_url)
    key = Fernet.generate_key().decode()

    def target(mode: str, keys: str | None) -> runner.SeedTarget:
        monkeypatch.setenv("MAIL_PROVIDER_MODE", mode)
        if keys is None:
            monkeypatch.delenv("TOKEN_ENCRYPTION_KEYS", raising=False)
        else:
            monkeypatch.setenv("TOKEN_ENCRYPTION_KEYS", keys)
        get_settings.cache_clear()
        return runner.check_target(get_settings())

    assert target("fake", key).mail_keyring is not None
    assert target("fake", None).mail_keyring is None
    assert target("real", key).mail_keyring is None


async def test_without_keys_the_seeded_mailboxes_get_no_tokens(
    target: runner.SeedTarget, owner_conn: AppConnection
) -> None:
    await _seed(target)
    assert await _credential_count(owner_conn) == 0


@pytest.fixture
async def fake_mail_app(
    test_database: HarnessDatabase, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[tuple[FastAPI, Keyring]]:
    key = Fernet.generate_key().decode()
    monkeypatch.setenv("DATABASE_URL", test_database.app_url)
    monkeypatch.setenv("ENABLE_TEST_LOGIN", "true")
    monkeypatch.setenv("MAIL_PROVIDER_MODE", "fake")
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEYS", key)
    get_settings.cache_clear()
    application = create_app()
    async with application.router.lifespan_context(application):
        yield application, Keyring([key])


async def test_a_seeded_member_can_create_an_outlook_draft_with_the_fake_provider(
    test_database: HarnessDatabase,
    owner_conn: AppConnection,
    fake_mail_app: tuple[FastAPI, Keyring],
) -> None:
    app, keyring = fake_mail_app
    target = runner.SeedTarget(
        conninfo=test_database.owner_url, password=runner.DEV_SEED_PASSWORD, mail_keyring=keyring
    )
    await _seed(target)
    mailboxes = await _credential_count(owner_conn)
    assert mailboxes > 0
    await runner.run_seed(target)  # a re-run keeps the stored tokens
    assert await _credential_count(owner_conn) == mailboxes

    # The seeded draft names the mailbox owner and a contact of theirs.
    async with owner_conn.transaction():
        cur = await owner_conn.execute(
            "select id, slug from organizations where slug = 'demo-programvara'"
        )
        org = await cur.fetchone()
    assert org is not None
    async with in_context(owner_conn, org_id=org["id"]):
        cur = await owner_conn.execute(
            "select d.contact_id, d.to_addresses, u.email from email_drafts d"
            " join users u on u.id = d.user_id where d.organization_id = %s",
            (org["id"],),
        )
        seeded = await cur.fetchone()
    assert seeded is not None

    base = "http://localhost:5173"
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        headers={**CSRF_HEADER, "origin": base}, transport=transport, base_url=base
    ) as client:
        response = await client.post("/api/test/login", json={"email": seeded["email"]})
        assert response.status_code == 204
        response = await client.post(
            f"/api/o/{org['slug']}/mail/drafts",
            json={
                "draft_id": str(uuid.uuid4()),
                "contact_id": str(seeded["contact_id"]),
                "to": seeded["to_addresses"],
                "subject": "Hej från demon",
                "body_text": "Hej!",
                "open_method": "outlook_web",
            },
        )
    assert response.status_code == 201, response.text
    assert response.json()["status"] == "created"
