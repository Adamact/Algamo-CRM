"""scripts/verify_restore.py (#110) against two real databases with three fictional
organizations: an identical copy passes; a restore that lacks rows or holds different
values fails, and only for the organization concerned; what production changed after the
restore point is not held against the restore."""

import importlib.util
import sys
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any

import psycopg
import pytest
from psycopg.rows import dict_row

from .conftest import (
    ADMIN_URL,
    OWNER_URL,
    PREFIX,
    HarnessDatabase,
    _create,
    _drop,
    _run_id,
    url_for,
)
from .test_db_privileges import HARDENING_LOCK_KEY, hardening_for_tests

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = ROOT / "migrations"
EVERY_ROW = 10_000  # a sample larger than the fixture: every row is compared


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "crm_verify_restore", ROOT / "scripts" / "verify_restore.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


verify_restore = _load()


@dataclass
class World:
    production: str  # database names
    restored: str
    orgs: dict[str, uuid.UUID]
    restore_point: datetime

    def owner(self, database: str) -> psycopg.Connection[dict[str, Any]]:
        return psycopg.connect(url_for(OWNER_URL, database), row_factory=dict_row, autocommit=True)

    def readers(self) -> tuple[Any, Any]:
        """Connections as crm_readonly (through SET ROLE, as the restore script does)."""
        return (
            verify_restore.connect(url_for(ADMIN_URL, self.restored), "crm_readonly"),
            verify_restore.connect(url_for(ADMIN_URL, self.production), "crm_readonly"),
        )


@contextmanager
def org_context(conn: psycopg.Connection[dict[str, Any]], org_id: uuid.UUID) -> Iterator[None]:
    with conn.transaction():
        conn.execute(
            "select set_config('app.org_id', %s, true), set_config('app.actor_type', 'system',"
            " true), set_config('app.source', 'system', true)",
            (str(org_id),),
        )
        yield


def _add_company(
    conn: psycopg.Connection[dict[str, Any]],
    org_id: uuid.UUID,
    name: str,
    created_at: datetime | None = None,
) -> uuid.UUID:
    with org_context(conn, org_id):
        row = conn.execute(
            "insert into companies (organization_id, name, status, created_at, updated_at)"
            " values (%s, %s, 'lead', coalesce(%s, now()), coalesce(%s, now())) returning id",
            (org_id, name, created_at, created_at),
        ).fetchone()
    assert row is not None
    return row["id"]


@pytest.fixture
def world(
    request: pytest.FixtureRequest,
    test_database: HarnessDatabase,
    admin_conn: psycopg.Connection,  # type: ignore[type-arg]
) -> Iterator[World]:
    """`production` with three organizations, and `restored` as its exact copy."""
    template = f"{PREFIX}{_run_id(request.config)}_tpl"
    suffix = uuid.uuid4().hex[:6]
    production = f"{test_database.name}_p{suffix}"
    restored = f"{test_database.name}_r{suffix}"
    _create(admin_conn, production, template)
    try:
        orgs = {key: uuid.uuid4() for key in "abc"}
        with psycopg.connect(
            url_for(OWNER_URL, production), row_factory=dict_row, autocommit=True
        ) as owner:
            for key, org_id in orgs.items():
                with org_context(owner, org_id):
                    owner.execute(
                        "insert into organizations (id, name, slug) values (%s, %s, %s)",
                        (org_id, f"Testbolaget {key.upper()}", f"verify-{key}-{suffix}"),
                    )
                # The same names in every organization: a leak would not show as a count.
                for name in ("Ängsbacka AB", "Björkdalen HB", "Östanvik Förening"):
                    _add_company(owner, org_id, name)
            point = owner.execute("select now() as t").fetchone()
        assert point is not None
        # crm_readonly and its grants (deploy/postgres/hardening.sql), as on the server.
        # Roles are cluster objects, so workers apply the file one at a time.
        admin_conn.execute("select pg_advisory_lock(%s)", (HARDENING_LOCK_KEY,))
        try:
            with psycopg.connect(url_for(ADMIN_URL, production), autocommit=True) as superuser:
                superuser.execute(hardening_for_tests().encode())
        finally:
            admin_conn.execute("select pg_advisory_unlock(%s)", (HARDENING_LOCK_KEY,))
        _create(admin_conn, restored, production)  # the "restore": an identical copy
        yield World(production, restored, orgs, point["t"])
    finally:
        _drop(admin_conn, restored)
        _drop(admin_conn, production)


def _verify(world: World, **options: Any) -> Any:
    restored, production = world.readers()
    try:
        return verify_restore.verify(
            restored,
            production,
            list(world.orgs.values()),
            MIGRATIONS,
            restore_point=options.pop("restore_point", world.restore_point),
            sample=EVERY_ROW,
            seed=1,
            **options,
        )
    finally:
        restored.close()
        production.close()


def test_an_identical_copy_passes(world: World) -> None:
    report = _verify(world)

    assert report.problems == []
    assert report.ok
    text = report.render()
    assert text.endswith("verify-restore: OK")
    for org_id in world.orgs.values():
        assert f"organization {org_id}" in text
    # Rows were really compared, per organization, through row-level security.
    assert text.count("sampled rows compared") == 3
    assert "0 sampled rows compared" not in text
    # Hashes only: no value of any row is ever printed.
    assert "Ängsbacka" not in text and "Testbolaget" not in text


def test_changed_values_in_one_organization_fail_only_for_it(world: World) -> None:
    with world.owner(world.restored) as owner, org_context(owner, world.orgs["b"]):
        # A value differs in the restore while the row claims to be unchanged.
        owner.execute("alter table companies disable trigger user")
        owner.execute(
            "update companies set name = 'Björkdalen KB' where organization_id = %s"
            " and name = 'Björkdalen HB'",
            (world.orgs["b"],),
        )
        owner.execute("alter table companies enable trigger user")

    report = _verify(world)

    assert not report.ok
    assert report.problems == [
        f"{world.orgs['b']}: a sampled row of companies differs from production"
    ]
    assert "verify-restore: 1 problem(s)" in report.render()
    assert "Björkdalen" not in report.render()


def test_rows_missing_from_the_restore_fail(world: World) -> None:
    # Production had a row at the restore point that the restore lacks.
    with world.owner(world.production) as owner:
        _add_company(
            owner, world.orgs["c"], "Saknad AB", world.restore_point - timedelta(minutes=5)
        )

    report = _verify(world)

    assert not report.ok
    assert report.problems == [
        f"{world.orgs['c']}: companies has 3 rows in the restore, production had 4"
    ]


def test_what_production_changed_after_the_restore_point_is_not_a_problem(world: World) -> None:
    with world.owner(world.production) as owner:
        _add_company(owner, world.orgs["a"], "Ny kund AB")  # created after the backup
        with org_context(owner, world.orgs["a"]):
            owner.execute(
                "update companies set name = 'Ängsbacka Nya AB' where organization_id = %s"
                " and name = 'Ängsbacka AB'",
                (world.orgs["a"],),
            )

    report = _verify(world)

    assert report.ok, report.problems
    assert "skipped (changed since)" in report.render()


def test_an_unknown_organization_shows_nothing_and_is_noted(world: World) -> None:
    stranger = uuid.uuid4()
    restored, production = world.readers()
    try:
        report = verify_restore.verify(
            restored, production, [stranger], MIGRATIONS, restore_point=world.restore_point
        )
    finally:
        restored.close()
        production.close()

    assert report.ok
    assert report.notes == [
        f"{stranger}: no rows to sample (an empty organization, or a wrong id?)"
    ]
    assert "rows: 0 restored, 0 in production" in report.render()


def test_an_older_schema_is_a_problem(world: World, tmp_path: Path) -> None:
    newer = tmp_path / "migrations"
    newer.mkdir()
    latest = verify_restore.latest_migration(MIGRATIONS)
    (newer / f"{latest + 1:04d}_later.sql").write_text("select 1;", encoding="utf-8")

    restored, production = world.readers()
    try:
        report = verify_restore.verify(
            restored, production, [], newer, restore_point=world.restore_point
        )
    finally:
        restored.close()
        production.close()

    assert [p.split(" (")[0] for p in report.problems] == [
        f"the restored schema is at migration {latest}, the code at {latest + 1}"
    ]


def test_the_command_line_exits_non_zero_on_a_mismatch(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = [
        "--restored",
        url_for(ADMIN_URL, world.restored),
        "--production",
        url_for(ADMIN_URL, world.production),
        "--role",
        "crm_readonly",
        "--restore-point",
        world.restore_point.astimezone(UTC).isoformat(),
        "--sample",
        str(EVERY_ROW),
        "--migrations",
        str(MIGRATIONS),
    ]
    for org_id in world.orgs.values():
        argv += ["--org", str(org_id)]

    assert verify_restore.main(argv) == 0
    assert capsys.readouterr().out.rstrip().endswith("verify-restore: OK")

    with world.owner(world.production) as owner:
        _add_company(
            owner, world.orgs["a"], "Saknad AB", world.restore_point - timedelta(minutes=1)
        )
    assert verify_restore.main(argv) == 1
    assert "PROBLEM:" in capsys.readouterr().out

    # Inspecting a restore without production (a new server): no comparison, exit 0.
    alone = [argv[0], argv[1], "--role", "crm_readonly", "--migrations", str(MIGRATIONS)]
    alone += ["--org", str(world.orgs["b"])]
    assert verify_restore.main(alone) == 0
    assert "latest audit entry" in capsys.readouterr().out
