import uuid

import psycopg
import pytest
from psycopg import sql

from .conftest import HARNESS_LOCK_KEY, OWNER_URL, drop_crashed_runs, url_for

pytestmark = pytest.mark.integration


def _exists(admin: psycopg.Connection, name: str) -> bool:  # type: ignore[type-arg]
    row = admin.execute("select 1 from pg_database where datname = %s", (name,)).fetchone()
    return row is not None


def test_crashed_runs_are_dropped_but_live_runs_are_kept(
    admin_conn: psycopg.Connection,  # type: ignore[type-arg]
) -> None:
    dead_run = uuid.uuid4().hex[:10]
    live_run = uuid.uuid4().hex[:10]
    dead = [f"crm_test_{dead_run}_tpl", f"crm_test_{dead_run}_gw0"]
    live = [f"crm_test_{live_run}_tpl", f"crm_test_{live_run}_gw0"]
    for name in dead + live:
        admin_conn.execute(sql.SQL("create database {}").format(sql.Identifier(name)))
    owner = psycopg.conninfo.conninfo_to_dict(OWNER_URL).get("user", "crm_owner")
    admin_conn.execute(
        sql.SQL("alter database {} owner to {}").format(
            sql.Identifier(live[1]), sql.Identifier(str(owner))
        )
    )

    # A live run keeps a connection open to its worker database.
    with psycopg.connect(url_for(OWNER_URL, live[1])):
        try:
            # Same lock as the harness, so no worker is between "template created" and
            # "keepalive opened" while we clean up.
            admin_conn.execute("select pg_advisory_lock(%s)", (HARNESS_LOCK_KEY,))
            try:
                drop_crashed_runs(admin_conn, current_run="someone-else")
            finally:
                admin_conn.execute("select pg_advisory_unlock(%s)", (HARNESS_LOCK_KEY,))

            assert not any(_exists(admin_conn, name) for name in dead)
            assert all(_exists(admin_conn, name) for name in live)
        finally:
            for name in live:
                admin_conn.execute(
                    sql.SQL("drop database if exists {} with (force)").format(sql.Identifier(name))
                )
