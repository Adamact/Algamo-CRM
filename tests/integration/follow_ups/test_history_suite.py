"""History for every mutating Uppföljning route (#100, R4).

`HISTORY` names, for each write route of the epic, the record_events entity type it must
write (actor, organization, entity, field, old → new, time) and the audit_log action its
issue specifies. A meta-test keeps it in step with the route registry. One scenario then
calls every route once, as an admin, and checks the rows each call wrote. Soft delete and
restore of non-working ranges and tasks appear as `deleted` and `restored` events.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

import httpx
import pytest

from crm.core import clock
from integration.conftest import AppConnection
from integration.follow_ups.test_engine import World, build_world
from integration.follow_ups.test_isolation_registry import FUP_ROUTES
from integration.follow_ups.test_outreach_log_api import as_user, slug_of
from integration.tenancy import in_context

pytestmark = pytest.mark.integration

# Monday 30 November 2026, 09:00 in Stockholm.
MONDAY = datetime(2026, 11, 30, 8, 0, tzinfo=UTC)


@dataclass(frozen=True)
class Expect:
    entity: str | None = None  # record_events.entity_type written by the actor
    action: str | None = None  # record_events.action, when it matters
    audit: str | None = None  # audit_log.action
    reason: str = ""  # why a route writes neither


HISTORY: dict[tuple[str, str], Expect] = {
    ("PUT", "/settings/calendar"): Expect(audit="org.settings_updated"),
    ("POST", "/settings/calendar/ranges"): Expect("non_working_range", "created"),
    ("PATCH", "/settings/calendar/ranges/{range_id}"): Expect("non_working_range", "updated"),
    ("DELETE", "/settings/calendar/ranges/{range_id}"): Expect("non_working_range", "deleted"),
    ("POST", "/settings/calendar/ranges/{range_id}/restore"): Expect(
        "non_working_range", "restored"
    ),
    ("PUT", "/settings/follow-ups"): Expect("follow_up_settings", audit="org.settings_updated"),
    ("POST", "/follow-ups/recompute"): Expect(
        reason="only flags the rows that would move; the job moves them, as the system, and"
        " writes one follow_up.recomputed audit entry per batch (#89, test_due_job)"
    ),
    ("PUT", "/settings/dashboard/funnel"): Expect(
        "dashboard_settings", audit="org.settings_updated"
    ),
    ("POST", "/people/{person_id}/outreach-log"): Expect("follow_up", "created"),
    ("POST", "/deals/{deal_id}/outreach-log"): Expect("follow_up", "created"),
    ("POST", "/outreach-events/{event_id}/void"): Expect(
        "follow_up", "updated", audit="outreach_event.voided"
    ),
    ("POST", "/follow-ups"): Expect("follow_up", "created", audit="follow_up.created"),
    ("PATCH", "/follow-ups/{follow_up_id}"): Expect("follow_up", "updated"),
    ("POST", "/follow-ups/{follow_up_id}/snooze"): Expect(
        "follow_up", "updated", audit="follow_up.snoozed"
    ),
    ("POST", "/follow-ups/{follow_up_id}/skip"): Expect(
        "follow_up", "updated", audit="follow_up.skipped"
    ),
    ("POST", "/follow-ups/{follow_up_id}/complete"): Expect(
        "follow_up", "updated", audit="follow_up.completed"
    ),
    ("POST", "/follow-ups/{follow_up_id}/mark-replied"): Expect(
        "follow_up", "updated", audit="follow_up.marked_replied"
    ),
    ("POST", "/follow-ups/{follow_up_id}/reassign"): Expect(
        "follow_up", "updated", audit="follow_up.reassigned"
    ),
    ("POST", "/follow-ups/{follow_up_id}/close-sequence"): Expect(
        "follow_up", "updated", audit="follow_up.sequence_closed"
    ),
    ("POST", "/follow-ups/{follow_up_id}/continue-sequence"): Expect(
        "follow_up", "updated", audit="follow_up.sequence_continued"
    ),
    ("POST", "/follow-ups/{follow_up_id}/cancel"): Expect(
        "follow_up", "updated", audit="follow_up.cancelled"
    ),
    ("POST", "/follow-ups/undo/{token}"): Expect("follow_up", "updated", audit="follow_up.undone"),
    ("POST", "/follow-ups/bulk"): Expect("follow_up", "updated", audit="follow_up.bulk_snooze"),
    ("POST", "/follow-ups/{follow_up_id}/draft"): Expect(
        reason="writes a draft in the member's own mailbox and an email_drafts status row;"
        " the follow-up changes only when the draft was sent (test_drafts, #94)"
    ),
    ("POST", "/tasks"): Expect("task", "created"),
    ("PATCH", "/tasks/{task_id}"): Expect("task", "updated"),
    ("POST", "/tasks/{task_id}/complete"): Expect("task", "updated"),
    ("POST", "/tasks/{task_id}/reopen"): Expect("task", "updated"),
    ("POST", "/tasks/{task_id}/links"): Expect("task_link", "created"),
    ("DELETE", "/tasks/{task_id}/links/{link_id}"): Expect("task_link", "deleted"),
    ("DELETE", "/tasks/{task_id}"): Expect("task", "deleted"),
    ("POST", "/tasks/{task_id}/restore"): Expect("task", "restored"),
    ("PUT", "/notifications/preferences"): Expect("notification_preference"),
    ("POST", "/notifications/read-all"): Expect("notification", "updated"),
    ("POST", "/notifications/{notification_id}/read"): Expect("notification", "updated"),
    ("POST", "/settings/goals"): Expect("org_goal", "created", audit="goal.created"),
    ("PATCH", "/settings/goals/{goal_id}"): Expect("org_goal", "updated", audit="goal.updated"),
    ("DELETE", "/settings/goals/{goal_id}"): Expect("org_goal", "deleted", audit="goal.archived"),
    ("POST", "/settings/goals/{goal_id}/restore"): Expect(
        "org_goal", "restored", audit="goal.restored"
    ),
}


def test_every_mutating_fup_route_has_a_history_expectation() -> None:
    writes = {key for key in FUP_ROUTES if key[0] != "GET"}
    assert set(HISTORY) == writes
    for key, expect in HISTORY.items():
        assert expect.entity or expect.audit or expect.reason.strip(), key


# --- the scenario ---------------------------------------------------------------------------


class Recorder:
    """Calls a route and checks the history rows that call wrote."""

    def __init__(self, client: httpx.AsyncClient, owner: AppConnection, w: World, slug: str):
        self.client, self.owner, self.w = client, owner, w
        self.base = f"/api/o/{slug}"
        self.done: set[tuple[str, str]] = set()
        self.problems: list[str] = []

    async def _marks(self) -> tuple[int, int]:
        async with in_context(self.owner, org_id=self.w.org):
            cur = await self.owner.execute(
                "select (select count(*) from record_events where organization_id = %(o)s) as r,"
                " (select count(*) from audit_log where organization_id = %(o)s) as a",
                {"o": self.w.org},
            )
            row = await cur.fetchone()
        assert row is not None
        return row["r"], row["a"]

    async def call(self, method: str, route: str, json: Any = None, **path: Any) -> dict[str, Any]:
        expect = HISTORY[(method, route)]
        records, audits = await self._marks()
        url = self.base + route.format(**{k: str(v) for k, v in path.items()})
        response = await self.client.request(method, url, json=json)
        label = f"{method} {route}"
        assert response.status_code < 300, f"{label}: {response.status_code} {response.text}"
        self.done.add((method, route))
        async with in_context(self.owner, org_id=self.w.org):
            cur = await self.owner.execute(
                "select * from (select *, row_number() over (order by occurred_at, id) as n"
                " from record_events where organization_id = %s) e where n > %s",
                (self.w.org, records),
            )
            events = list(await cur.fetchall())
            cur = await self.owner.execute(
                "select * from (select *, row_number() over (order by occurred_at, id) as n"
                " from audit_log where organization_id = %s) a where n > %s",
                (self.w.org, audits),
            )
            logged = list(await cur.fetchall())
        if expect.entity:
            mine = [
                e
                for e in events
                if e["entity_type"] == expect.entity
                and (expect.action is None or e["action"] == expect.action)
            ]
            if not mine:
                found = sorted({(e["entity_type"], e["action"]) for e in events})
                self.problems.append(f"{label}: no {expect.entity} {expect.action} event; {found}")
            for e in mine:
                if (e["actor_type"], e["actor_user_id"]) != ("user", self.w.admin):
                    self.problems.append(
                        f"{label}: event by {e['actor_type']} {e['actor_user_id']}"
                    )
                if e["action"] == "updated" and (
                    not e["field"] or e["old_value"] == e["new_value"]
                ):
                    self.problems.append(f"{label}: an update without a field change: {dict(e)}")
        if expect.audit:
            actions = [a["action"] for a in logged if a["actor_user_id"] == self.w.admin]
            if expect.audit not in actions:
                self.problems.append(f"{label}: no audit {expect.audit}; {actions}")
        body: dict[str, Any] = response.json() if response.content else {}
        return body

    async def get(self, path: str, **params: Any) -> Any:
        response = await self.client.get(self.base + path, params=params)
        assert response.status_code == 200, (path, response.text)
        return response.json()


async def _follow_up(r: Recorder, contact: uuid.UUID) -> dict[str, Any]:
    listed = await r.get("/follow-ups", contact_id=str(contact))
    return next(f for f in listed["follow_ups"] if f["status"] == "open")


@pytest.fixture
async def world(owner_conn: AppConnection) -> World:
    return await build_world(owner_conn, "Historik AB")


async def test_every_mutating_route_writes_its_history(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    w = world
    await as_user(app_conn, client, w.admin)
    r = Recorder(client, owner_conn, w, await slug_of(owner_conn, w.org))

    with clock.freeze(MONDAY):
        # Settings: calendar, ranges, follow-up rules, funnel.
        cal = await r.get("/settings/calendar")
        await r.call(
            "PUT",
            "/settings/calendar",
            {"working_weekdays": [1, 2, 3, 4], "expected_updated_at": cal.get("updated_at")},
        )
        rng = {"start_date": "2027-07-12", "end_date": "2027-07-16", "label": "Sommarstängt"}
        made = await r.call("POST", "/settings/calendar/ranges", rng)
        range_id = (made.get("range") or made)["id"]
        await r.call(
            "PATCH",
            "/settings/calendar/ranges/{range_id}",
            {**rng, "label": "Sommarstängt v. 28"},
            range_id=range_id,
        )
        await r.call("DELETE", "/settings/calendar/ranges/{range_id}", range_id=range_id)
        await r.call("POST", "/settings/calendar/ranges/{range_id}/restore", range_id=range_id)

        rules = await r.get("/settings/follow-ups")
        await r.call(
            "PUT",
            "/settings/follow-ups",
            {
                **{
                    k: v
                    for k, v in rules.items()
                    if k not in ("id", "updated_at", "updated_by", "can_edit")
                },
                "max_attempts": 1,
                "expected_updated_at": rules["updated_at"],
            },
        )
        funnel = await r.get("/settings/dashboard/funnel")
        await r.call(
            "PUT",
            "/settings/dashboard/funnel",
            {
                "last_step_label": "Avtal klart",
                "stages": [
                    {"stage_id": s["stage_id"], "funnel_step": s.get("funnel_step")}
                    for s in funnel.get("stages", [])
                ],
                "expected_updated_at": funnel.get("updated_at"),
            },
        )

        # Outreach log and void.
        logged = await r.call(
            "POST", "/people/{person_id}/outreach-log", {"channel": "phone"}, person_id=w.cilla
        )
        await r.call(
            "POST",
            "/deals/{deal_id}/outreach-log",
            {"channel": "email", "contact_id": str(w.bo)},
            deal_id=w.deal,
        )
        await r.call(
            "POST",
            "/outreach-events/{event_id}/void",
            {"reason": "Fel kontakt"},
            event_id=logged["event_id"],
        )

        # Actions on automatic follow-ups (max one attempt: skipping asks for a review).
        await r.call(
            "POST", "/people/{person_id}/outreach-log", {"channel": "phone"}, person_id=w.anna
        )
        fu = await _follow_up(r, w.anna)
        token = fu["updated_at"]
        fu = (
            await r.call(
                "PATCH",
                "/follow-ups/{follow_up_id}",
                {"note": "Ring efter lunch", "expected_updated_at": token},
                follow_up_id=fu["id"],
            )
        )["follow_up"]
        fu = (
            await r.call(
                "POST",
                "/follow-ups/{follow_up_id}/snooze",
                {"date": "2026-12-08", "expected_updated_at": fu["updated_at"]},
                follow_up_id=fu["id"],
            )
        )["follow_up"]
        fu = (
            await r.call(
                "POST",
                "/follow-ups/{follow_up_id}/reassign",
                {"owner_user_id": str(w.member), "expected_updated_at": fu["updated_at"]},
                follow_up_id=fu["id"],
            )
        )["follow_up"]
        bulk = await r.call(
            "POST",
            "/follow-ups/bulk",
            {
                "action": "snooze",
                "items": [{"id": fu["id"], "expected_updated_at": fu["updated_at"]}],
                "params": {"date": "2026-12-09"},
            },
        )
        assert bulk.get("skipped", []) == [], bulk
        fu = await _follow_up(r, w.anna)
        skipped = await r.call(
            "POST",
            "/follow-ups/{follow_up_id}/skip",
            {"mode": "next_attempt", "expected_updated_at": fu["updated_at"]},
            follow_up_id=fu["id"],
        )
        await r.call("POST", "/follow-ups/undo/{token}", token=skipped["undo_token"])
        fu = await _follow_up(r, w.anna)
        await r.call(
            "POST",
            "/follow-ups/{follow_up_id}/skip",
            {"mode": "next_attempt", "expected_updated_at": fu["updated_at"]},
            follow_up_id=fu["id"],
        )
        review = await _follow_up(r, w.anna)
        assert review["kind"] == "final_review", review
        await r.call(
            "POST",
            "/follow-ups/{follow_up_id}/continue-sequence",
            {"expected_updated_at": review["updated_at"]},
            follow_up_id=review["id"],
        )
        fu = await _follow_up(r, w.anna)
        await r.call(
            "POST",
            "/follow-ups/{follow_up_id}/complete",
            {"channel": "phone", "schedule_next": True, "expected_updated_at": fu["updated_at"]},
            follow_up_id=fu["id"],
        )
        review = await _follow_up(r, w.anna)
        await r.call(
            "POST",
            "/follow-ups/{follow_up_id}/close-sequence",
            {"expected_updated_at": review["updated_at"]},
            follow_up_id=review["id"],
        )
        await r.call(
            "POST", "/people/{person_id}/outreach-log", {"channel": "phone"}, person_id=w.bo
        )
        fu = await _follow_up(r, w.bo)
        await r.call(
            "POST",
            "/follow-ups/{follow_up_id}/mark-replied",
            {"channel": "phone", "expected_updated_at": fu["updated_at"]},
            follow_up_id=fu["id"],
        )

        # A manual reminder, cancelled.
        reminder = await r.call(
            "POST",
            "/follow-ups",
            {"deal_id": str(w.deal), "due_date": "2026-12-04", "note": "Ring om avtalet"},
        )
        reminder = reminder.get("follow_up", reminder)
        await r.call(
            "POST",
            "/follow-ups/{follow_up_id}/cancel",
            {"expected_updated_at": reminder["updated_at"]},
            follow_up_id=reminder["id"],
        )

        # Tasks.
        task = await r.call(
            "POST",
            "/tasks",
            {
                "title": "Skicka referenscase",
                "due_date": date(2026, 12, 2).isoformat(),
                "links": [{"entity_type": "company", "id": str(w.company)}],
            },
        )
        task = task.get("task", task)
        await r.call(
            "PATCH",
            "/tasks/{task_id}",
            {
                "changes": [
                    {"field": "title", "expected": task["title"], "value": "Skicka två case"}
                ]
            },
            task_id=task["id"],
        )
        await r.call("POST", "/tasks/{task_id}/complete", task_id=task["id"])
        await r.call("POST", "/tasks/{task_id}/reopen", task_id=task["id"])
        linked = await r.call(
            "POST",
            "/tasks/{task_id}/links",
            {"entity_type": "person", "id": str(w.cilla)},
            task_id=task["id"],
        )
        link = next(link for link in linked["task"]["links"] if link.get("entity_type") == "person")
        await r.call(
            "DELETE", "/tasks/{task_id}/links/{link_id}", task_id=task["id"], link_id=link["id"]
        )
        await r.call("DELETE", "/tasks/{task_id}", task_id=task["id"])
        await r.call("POST", "/tasks/{task_id}/restore", task_id=task["id"])

        # Notifications.
        prefs = await r.get("/notifications/preferences")
        await r.call(
            "PUT",
            "/notifications/preferences",
            {
                "preferences": [
                    {"type": p["type"], "enabled": not p["enabled"]} for p in prefs["preferences"]
                ]
            },
        )
        ids = []
        async with in_context(owner_conn, org_id=w.org):
            for key in ("a", "b"):
                cur = await owner_conn.execute(
                    "insert into notifications (organization_id, recipient_user_id, type, params,"
                    " link_path, dedupe_key) values (%s, %s, 'daily_summary',"
                    ' \'{"due": 1, "overdue": 0, "tasks": 0}\', \'/follow-ups\', %s)'
                    " returning id",
                    (w.org, w.admin, f"history:{key}"),
                )
                row = await cur.fetchone()
                assert row is not None
                ids.append(row["id"])
        await r.call("POST", "/notifications/{notification_id}/read", notification_id=ids[0])
        await r.call("POST", "/notifications/read-all")

        # Goals (#99): create, edit, archive, restore.
        goal = await r.call(
            "POST",
            "/settings/goals",
            {
                "name": "Försäljning 2027",
                "period_start": "2027-01-01",
                "period_end": "2027-12-31",
                "target_amount_minor": 120_000_000,
                "currency": "SEK",
                "include_in_kind": True,
                "show_on_dashboard": True,
            },
        )
        goal = goal.get("goal", goal)
        goal = await r.call(
            "PATCH",
            "/settings/goals/{goal_id}",
            {"target_amount_minor": 150_000_000, "expected_updated_at": goal["updated_at"]},
            goal_id=goal["id"],
        )
        goal = goal.get("goal", goal)
        await r.call("DELETE", "/settings/goals/{goal_id}", goal_id=goal["id"])
        await r.call("POST", "/settings/goals/{goal_id}/restore", goal_id=goal["id"])

    assert r.problems == []
    untested = {k for k, e in HISTORY.items() if e.entity or e.audit} - r.done
    assert untested == set(), f"routes the scenario did not call: {sorted(untested)}"
