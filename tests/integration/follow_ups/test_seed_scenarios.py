"""The follow-up seed (#100): every scenario exists in each demo organization, built
through the engine (history rows with the seed's source), on fictional data only."""

from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from crm.core import clock
from crm.dashboard import goals
from crm.follow_ups import engine
from crm.seed import runner
from integration.conftest import AppConnection, HarnessDatabase
from integration.tenancy import in_context

pytestmark = pytest.mark.integration

ORGS = ("Demo Programvara AB", "Exempel Bygg & Service AB", "Demo Partnerförening")
# Friday 2 January 2026: the first working day on or after the seed's base date.
TODAY = date(2026, 1, 2)


async def _facts(owner: AppConnection, org_id: Any) -> dict[str, Any]:
    async with in_context(owner, org_id=org_id):
        calendar = await engine.org_calendar_at(owner, org_id, datetime(2026, 1, 2, 9, tzinfo=UTC))
        overdue = calendar.calendar.subtract_working_days(TODAY, 2)
        cur = await owner.execute(
            """
            select
              count(*) filter (where f.status = 'open' and f.kind = 'no_reply'
                               and f.due_date = %(overdue)s) as overdue_2,
              count(*) filter (where f.status = 'open' and f.due_date = %(today)s) as due_today,
              count(*) filter (where f.status = 'open' and f.due_date > %(today)s) as upcoming,
              count(*) filter (where f.status = 'open' and f.kind = 'final_review') as final,
              count(*) filter (where f.last_signal = 'auto_reply') as auto_reply,
              count(*) filter (where f.last_signal = 'bounce') as bounce,
              count(*) filter (where f.status = 'open' and f.snooze_count > 0) as snoozed,
              count(*) filter (where f.status = 'skipped') as skipped,
              count(*) filter (where f.status = 'replied') as replied,
              count(*) filter (where f.kind = 'manual' and f.contact_id is null) as deal_only
            from follow_ups f where f.organization_id = %(org)s
            """,
            {"org": org_id, "today": TODAY, "overdue": overdue},
        )
        facts = dict(await cur.fetchone() or {})
        cur = await owner.execute(
            """
            select
              (select count(*) from outreach_events where organization_id = %(org)s
                and voided_at is not null) as voided,
              (select count(*) from outreach_events e
                 join follow_ups first on first.trigger_event_id = e.id
                 join follow_ups second on second.contact_id = e.contact_id
                where e.organization_id = %(org)s and e.occurred_at::date = '2025-12-19'
                  and first.attempt_number = 1 and first.status = 'done'
                  and first.due_date > '2025-12-24'
                  and second.attempt_number = 2 and second.status = 'open'
                  and second.due_date > '2026-01-01') as julafton,
              (select count(*) from tasks where organization_id = %(org)s and status = 'todo'
                and due_date = %(today)s) as tasks_today,
              (select count(*) from tasks where organization_id = %(org)s and status = 'todo'
                and due_date < %(today)s) as tasks_overdue,
              (select count(*) from task_links l join companies c on c.id = l.company_id
                where l.organization_id = %(org)s and c.deleted_at is not null) as task_on_deleted,
              (select count(*) from notifications where organization_id = %(org)s
                and read_at is null) as unread,
              (select count(*) from notifications where organization_id = %(org)s
                and read_at is not null) as read,
              (select count(*) from field_options o where o.organization_id = %(org)s
                and o.object_type = 'company' and o.field_key = 'lead_source' and o.is_active
                and not exists (select 1 from companies c
                  where c.organization_id = o.organization_id
                  and c.lead_source = o.value and c.deleted_at is null)) as unused_sources,
              (select count(*) from follow_ups f join memberships m
                 on m.organization_id = f.organization_id and m.user_id = f.owner_user_id
                where f.organization_id = %(org)s and f.status = 'open'
                  and m.status = 'deactivated') as former_owned,
              (select count(*) from record_events where organization_id = %(org)s
                and entity_type = 'follow_up' and source = 'seed') as history,
              (select count(*) from pipelines where organization_id = %(org)s
                and kind = 'sponsorship' and deleted_at is null) as sponsorship_pipelines
            """,
            {"org": org_id, "today": TODAY},
        )
        facts.update(dict(await cur.fetchone() or {}))
        with clock.freeze(datetime(2026, 1, 2, 9, tzinfo=UTC)):
            ctx = SimpleNamespace(org=SimpleNamespace(id=org_id))
            widgets = await goals.dashboard_goals(owner, ctx)  # type: ignore[arg-type]
        facts["goal_percent"] = next(
            (g.percent for g in widgets.goals if g.name == "Sponsorintäkter säsongen"), None
        )
    return facts


async def test_every_scenario_is_seeded_in_every_demo_organization(
    test_database: HarnessDatabase, owner_conn: AppConnection
) -> None:
    target = runner.SeedTarget(conninfo=test_database.owner_url, password=runner.DEV_SEED_PASSWORD)
    await runner.run_seed(target, reset=True)
    goals_seen = 0
    for name in ORGS:
        cur = await owner_conn.execute("select id from organizations where name = %s", (name,))
        org = await cur.fetchone()
        assert org is not None, name
        facts = await _facts(owner_conn, org["id"])
        expected_positive = (
            "overdue_2",
            "due_today",
            "final",
            "auto_reply",
            "bounce",
            "snoozed",
            "skipped",
            "deal_only",
            "voided",
            "julafton",
            "tasks_today",
            "tasks_overdue",
            "task_on_deleted",
            "unread",
            "read",
            "history",
        )
        missing = [key for key in expected_positive if not facts[key]]
        assert missing == [], f"{name}: {missing} in {facts}"
        assert facts["upcoming"] >= 3, (name, facts)
        # The reply and the colleague's reply.
        assert facts["replied"] >= 2, (name, facts)
        assert facts["unused_sources"] == 0, (name, facts)
        if name == "Demo Partnerförening":
            assert facts["former_owned"] >= 1, facts
        if facts["sponsorship_pipelines"]:
            assert 55 <= (facts["goal_percent"] or 0) <= 65, (name, facts)
            goals_seen += 1

    assert goals_seen >= 1, "no organization has a sponsorship pipeline with a goal"

    # A second run without --reset adds nothing.
    async def counts() -> dict[str, int]:
        cur = await owner_conn.execute(
            "select (select count(*) from follow_ups) as f,"
            " (select count(*) from outreach_events) as e,"
            " (select count(*) from notifications) as n,"
            " (select count(*) from tasks) as t"
        )
        return dict(await cur.fetchone() or {})

    before = await counts()
    await runner.run_seed(target)
    assert await counts() == before
