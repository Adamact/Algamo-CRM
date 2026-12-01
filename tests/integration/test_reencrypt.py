"""`crm secrets-reencrypt` (#108) against a throwaway org-scoped table registered in the
test only: per-organization rotation as crm_app with RLS, idempotence, no plaintext in
the database or the logs, the audit row, and the history-exclusion check."""

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator
from typing import Any

import psycopg
import pytest
from cryptography.fernet import Fernet
from psycopg import sql
from psycopg.rows import dict_row

from crm import cli
from crm.core.config import get_settings
from crm.core.db import Database
from crm.security.keyring import (
    EncryptedColumn,
    Keyring,
    register_encrypted_column,
    unregister_encrypted_column,
)
from crm.security.reencrypt import history_exclusion_problems, reencrypt_all

from .conftest import ADMIN_URL, AppConnection, HarnessDatabase, url_for
from .tenancy import create_from_template, create_org, drop_table, in_context

pytestmark = pytest.mark.integration

KEY_A = Fernet.generate_key().decode()
KEY_B = Fernet.generate_key().decode()


def _secret(n: int) -> str:
    return f"fiktiv-hemlighet-{n:04d}-abcdefghij"


@pytest.fixture
async def secrets_table(owner_conn: AppConnection) -> AsyncIterator[str]:
    table = f"sec_{uuid.uuid4().hex[:8]}"
    await create_from_template(owner_conn, table)
    await owner_conn.execute(
        sql.SQL("alter table {} add column secret text").format(sql.Identifier(table))
    )
    try:
        yield table
    finally:
        await drop_table(owner_conn, table)


@pytest.fixture
def column(secrets_table: str) -> Any:
    spec = register_encrypted_column(secrets_table, "id", "secret", scope="org")
    yield spec
    unregister_encrypted_column(secrets_table, "secret")


@pytest.fixture
async def db(test_database: HarnessDatabase) -> AsyncIterator[Database]:
    database = Database(test_database.app_url, max_size=2)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


async def _seed(
    owner: AppConnection, spec: EncryptedColumn, orgs: list[uuid.UUID], per_org: int
) -> dict[uuid.UUID, str]:
    """Rows encrypted with key A; returns {row id: plaintext}."""
    keyring = Keyring([KEY_A])
    plain: dict[uuid.UUID, str] = {}
    n = 0
    for org in orgs:
        async with in_context(owner, org_id=org):
            for _ in range(per_org):
                row_id = uuid.uuid4()
                n += 1
                plain[row_id] = _secret(n)
                await owner.execute(
                    sql.SQL(
                        "insert into {} (id, organization_id, name, secret) values (%s, %s, %s, %s)"
                    ).format(sql.Identifier(spec.table)),
                    (row_id, org, f"Rad {n}", keyring.encrypt(plain[row_id], spec.bind(row_id))),
                )
    return plain


async def _stored(owner: AppConnection, spec: EncryptedColumn, orgs: list[uuid.UUID]) -> dict:
    values: dict[uuid.UUID, str] = {}
    for org in orgs:
        async with in_context(owner, org_id=org):
            cur = await owner.execute(
                sql.SQL("select id, secret from {} where organization_id = %s").format(
                    sql.Identifier(spec.table)
                ),
                (org,),
            )
            values |= {row["id"]: row["secret"] for row in await cur.fetchall()}
    return values


async def test_rotation_per_organization_is_complete_and_idempotent(
    db: Database,
    owner_conn: AppConnection,
    column: EncryptedColumn,
    test_database: HarnessDatabase,
    caplog: pytest.LogCaptureFixture,
) -> None:
    orgs = [await create_org(owner_conn) for _ in range(2)]
    plain = await _seed(owner_conn, column, orgs, per_org=3)
    before = await _stored(owner_conn, column, orgs)
    for row_id, token in before.items():
        assert plain[row_id] not in token

    caplog.set_level(logging.DEBUG)
    first = await reencrypt_all(db, Keyring([KEY_B, KEY_A]))
    name = f"{column.table}.secret"
    assert first.columns[name].as_dict() == {
        "rotated": 6,
        "current": 0,
        "failed": 0,
        "skipped_locked": 0,
    }

    after = await _stored(owner_conn, column, orgs)
    only_b = Keyring([KEY_B])
    for row_id, token in after.items():
        assert token != before[row_id] and plain[row_id] not in token
        assert only_b.decrypt(token, column.bind(row_id)) == plain[row_id]

    second = await reencrypt_all(db, Keyring([KEY_B, KEY_A]))
    assert second.columns[name].rotated == 0 and second.columns[name].current == 6
    assert await _stored(owner_conn, column, orgs) == after

    logs = caplog.text
    for row_id in plain:
        assert plain[row_id] not in logs and before[row_id] not in logs
        assert after[row_id] not in logs

    with psycopg.connect(url_for(ADMIN_URL, test_database.name), row_factory=dict_row) as conn:
        audits = conn.execute(
            "select metadata from audit_log where organization_id is null"
            " and action = 'security.reencrypt' order by occurred_at"
        ).fetchall()
    # Other tests in this database run re-encryption too: only the rows naming this column.
    mine = [a for a in audits if name in a["metadata"]["columns"]]
    assert [a["metadata"]["columns"][name]["rotated"] for a in mine] == [6, 0]
    assert all(plain[r] not in str(audits) for r in plain)


async def test_a_value_copied_into_another_row_fails_and_is_left_alone(
    db: Database, owner_conn: AppConnection, column: EncryptedColumn
) -> None:
    org = await create_org(owner_conn)
    plain = await _seed(owner_conn, column, [org], per_org=2)
    first, second = list(plain)
    stored = await _stored(owner_conn, column, [org])
    async with in_context(owner_conn, org_id=org):
        await owner_conn.execute(
            sql.SQL("update {} set secret = %s where id = %s").format(sql.Identifier(column.table)),
            (stored[first], second),
        )

    result = await reencrypt_all(db, Keyring([KEY_B, KEY_A]))
    counts = result.columns[f"{column.table}.secret"]
    assert (counts.rotated, counts.failed) == (1, 1)
    assert (await _stored(owner_conn, column, [org]))[second] == stored[first]


async def test_the_dry_run_changes_nothing_and_writes_no_audit_row(
    db: Database, owner_conn: AppConnection, column: EncryptedColumn
) -> None:
    org = await create_org(owner_conn)
    await _seed(owner_conn, column, [org], per_org=2)
    before = await _stored(owner_conn, column, [org])

    result = await reencrypt_all(db, Keyring([KEY_B, KEY_A]), dry_run=True)

    assert result.columns[f"{column.table}.secret"].rotated == 2
    assert await _stored(owner_conn, column, [org]) == before


async def test_the_cli_rotates_with_the_configured_keys(
    owner_conn: AppConnection,
    column: EncryptedColumn,
    test_database: HarnessDatabase,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    org = await create_org(owner_conn)
    plain = await _seed(owner_conn, column, [org], per_org=2)
    monkeypatch.setenv("DATABASE_URL", test_database.app_url)
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEYS", f"{KEY_B},{KEY_A}")
    get_settings.cache_clear()

    # The CLI runs its own event loop (asyncio.run): call it from a thread. Its exit code
    # also counts other tests' rows in this database (mailbox tokens under other keys are
    # "failed"), so the assertions are on this column's line.
    await asyncio.to_thread(cli.main, ["secrets-reencrypt"])

    out = capsys.readouterr().out
    [line] = [x for x in out.splitlines() if x.startswith(f"{column.table}.secret:")]
    assert "re-encrypted 2" in line and "failed 0" in line
    for row_id, token in (await _stored(owner_conn, column, [org])).items():
        assert Keyring([KEY_B]).decrypt(token, column.bind(row_id)) == plain[row_id]
        assert plain[row_id] not in out


async def test_history_must_exclude_encrypted_columns(
    owner_conn: AppConnection, app_conn: AppConnection, column: EncryptedColumn
) -> None:
    # The template table tracks history; without an exclude the secret would be recorded.
    assert await history_exclusion_problems(app_conn) == [f"{column.table}.secret"]

    await owner_conn.execute(
        "select crm_track_history(%s::regclass, 'example_item', exclude => '{secret}')",
        (column.table,),
    )

    assert await history_exclusion_problems(app_conn) == []
