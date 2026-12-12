"""Uppföljning's tables in the catalog (#100): each one carries organization_id, has row
level security enabled and forced, and has a policy that applies to the app role. The
checks run as that role, which is neither superuser nor BYPASSRLS, so RLS applies to it."""

import pytest

from integration.conftest import AppConnection
from integration.isolation.schema_checks import APP_ROLE, table_violations

pytestmark = pytest.mark.integration

FUP_TABLES = (
    "org_calendar_settings",
    "org_non_working_days",
    "org_follow_up_settings",
    "org_follow_up_stop_stages",
    "outreach_events",
    "follow_ups",
    "tasks",
    "task_links",
    "notifications",
    "notification_preferences",
    "org_dashboard_settings",
    "org_goals",
    "deal_stage_transitions",
)
R3_CHECKS = {"organization_id", "organization_fk", "organization_index", "rls", "app_policy"}


async def test_the_suite_runs_as_the_app_role_without_bypass(app_conn: AppConnection) -> None:
    cur = await app_conn.execute(
        "select current_user as name, rolsuper, rolbypassrls from pg_roles"
        " where rolname = current_user"
    )
    role = await cur.fetchone()
    assert role is not None
    assert role["name"] == APP_ROLE
    assert not role["rolsuper"] and not role["rolbypassrls"]


async def test_every_fup_table_is_scoped_by_organization_and_rls(
    owner_conn: AppConnection,
) -> None:
    problems = []
    for table in FUP_TABLES:
        problems += [
            str(v)
            for v in await table_violations(owner_conn, "public", table)
            if v.check in R3_CHECKS
        ]
    assert problems == []


async def test_each_fup_table_is_filtered_by_the_current_organization(
    owner_conn: AppConnection,
) -> None:
    """The app role's policy compares organization_id with the session's organization,
    both for reading (USING) and for writing (WITH CHECK)."""
    cur = await owner_conn.execute(
        "select tablename, qual, with_check from pg_policies where schemaname = 'public'"
        " and tablename = any(%s) and policyname = 'org_isolation'"
        " and roles && array['public', %s]::name[]",
        (list(FUP_TABLES), APP_ROLE),
    )
    policies = {row["tablename"]: row for row in await cur.fetchall()}
    assert sorted(policies) == sorted(FUP_TABLES)
    expected = "(organization_id = crm_current_org_id())"
    for table, policy in policies.items():
        assert policy["qual"] == expected, table
        assert policy["with_check"] == expected, table
