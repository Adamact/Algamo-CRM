"""Uppföljning's isolation registry (#100): every FUP route and worker job, named here, with
checks that organization A can neither read nor change organization B's data (R3).

The repo-wide contract (`tests/integration/isolation`) already calls every org endpoint
that takes record ids with B's ids. This suite adds what is specific to the epic:

- The registry below. A meta-test fails when a route under an FUP prefix, or a job in an
  FUP worker module, is missing from it (or listed here but gone).
- The routes that opt out of the contract (no record id in the path) are probed with
  bodies and query parameters naming B's records, as a member of both organizations in
  A's context: B's rows must not change and B's ids must not come back.
- Dashboard and queue aggregates must not move in A when B grows by orders of magnitude,
  and must move in B (so the check is not vacuous).
- Each per-organization job, run for A, changes nothing in B; each sweep fans out to a
  registered per-organization job.

"No mutation" is the repo's snapshot: a digest of every org-scoped table's rows of B
(counts and full row text, so `updated_at` too), before and after.
"""

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from crm.core.db import Database
from crm.tenant.endpoints import NO_RECORD_INPUT, iter_org_endpoints
from crm.worker.job import spec_of
from crm.worker.jobs import FUNCTIONS
from crm.worker.jobs.follow_ups import compute_follow_up_due
from crm.worker.jobs.notifications import generate_daily_notifications_for_org
from integration.conftest import AppConnection, HarnessDatabase
from integration.isolation.conftest import ClientFactory
from integration.isolation.contract import _diff, snapshot
from integration.isolation.fixtures import IsolationFixtures
from integration.isolation.jobs import assert_job_isolated
from integration.tenancy import in_context

pytestmark = pytest.mark.integration

ORG = "/api/o/{org_slug}"

# Every Uppföljning route, by area. Paths are relative to /api/o/{org_slug}.
FUP_ROUTES: dict[tuple[str, str], str] = {
    # Calendar and working days (#86, #87)
    ("GET", "/settings/calendar"): "settings",
    ("PUT", "/settings/calendar"): "settings",
    ("GET", "/settings/calendar/ranges"): "settings",
    ("POST", "/settings/calendar/ranges"): "settings",
    ("PATCH", "/settings/calendar/ranges/{range_id}"): "settings",
    ("DELETE", "/settings/calendar/ranges/{range_id}"): "settings",
    ("POST", "/settings/calendar/ranges/{range_id}/restore"): "settings",
    ("GET", "/calendar/days"): "calendar",
    ("GET", "/calendar/holidays"): "calendar",
    ("GET", "/calendar/snooze-dates"): "calendar",
    # Follow-up rules and the recompute (#88, #89)
    ("GET", "/settings/follow-ups"): "settings",
    ("PUT", "/settings/follow-ups"): "settings",
    ("GET", "/settings/follow-ups/preview"): "settings",
    ("GET", "/follow-ups/recompute/preview"): "recompute",
    ("POST", "/follow-ups/recompute"): "recompute",
    ("GET", "/follow-ups/recompute/status"): "recompute",
    # Outreach log (#90)
    ("POST", "/people/{person_id}/outreach-log"): "outreach log",
    ("POST", "/deals/{deal_id}/outreach-log"): "outreach log",
    ("POST", "/outreach-events/{event_id}/void"): "outreach log",
    ("GET", "/people/{contact_id}/outreach"): "outreach log",
    # Queue, actions, bulk (#91, #92)
    ("GET", "/follow-ups/queue"): "queue",
    ("GET", "/follow-ups/queue/contacts/{contact_id}/recent"): "queue",
    ("GET", "/follow-ups"): "actions",
    ("POST", "/follow-ups"): "actions",
    ("PATCH", "/follow-ups/{follow_up_id}"): "actions",
    ("POST", "/follow-ups/{follow_up_id}/snooze"): "actions",
    ("POST", "/follow-ups/{follow_up_id}/skip"): "actions",
    ("POST", "/follow-ups/{follow_up_id}/complete"): "actions",
    ("POST", "/follow-ups/{follow_up_id}/mark-replied"): "actions",
    ("POST", "/follow-ups/{follow_up_id}/reassign"): "actions",
    ("POST", "/follow-ups/{follow_up_id}/close-sequence"): "actions",
    ("POST", "/follow-ups/{follow_up_id}/continue-sequence"): "actions",
    ("POST", "/follow-ups/{follow_up_id}/cancel"): "actions",
    ("POST", "/follow-ups/undo/{token}"): "actions",
    ("POST", "/follow-ups/bulk"): "bulk",
    # Drafts, "Öppna utkast" (#94)
    ("POST", "/follow-ups/{follow_up_id}/draft"): "drafts",
    # Tasks (#95)
    ("GET", "/tasks"): "tasks",
    ("POST", "/tasks"): "tasks",
    ("GET", "/tasks/{task_id}"): "tasks",
    ("PATCH", "/tasks/{task_id}"): "tasks",
    ("DELETE", "/tasks/{task_id}"): "tasks",
    ("POST", "/tasks/{task_id}/restore"): "tasks",
    ("POST", "/tasks/{task_id}/complete"): "tasks",
    ("POST", "/tasks/{task_id}/reopen"): "tasks",
    ("POST", "/tasks/{task_id}/links"): "tasks",
    ("DELETE", "/tasks/{task_id}/links/{link_id}"): "tasks",
    # Notifications (#96)
    ("GET", "/notifications"): "notifications",
    ("GET", "/notifications/summary"): "notifications",
    ("GET", "/notifications/preferences"): "notifications",
    ("PUT", "/notifications/preferences"): "notifications",
    ("POST", "/notifications/read-all"): "notifications",
    ("POST", "/notifications/{notification_id}/read"): "notifications",
    # Dashboard and funnel (#97, #98)
    ("GET", "/dashboard/kpis"): "dashboard",
    ("GET", "/dashboard/pipeline"): "dashboard",
    ("GET", "/dashboard/overdue-by-member"): "dashboard",
    ("GET", "/dashboard/reply-rate"): "dashboard",
    ("GET", "/dashboard/lead-sources"): "dashboard",
    ("GET", "/dashboard/funnel"): "funnel",
    ("GET", "/dashboard/funnel/units"): "funnel",
    ("GET", "/settings/dashboard/funnel"): "funnel",
    ("PUT", "/settings/dashboard/funnel"): "funnel",
    # Goals (#99)
    ("GET", "/dashboard/goals"): "goals",
    ("GET", "/settings/goals"): "goals",
    ("POST", "/settings/goals"): "goals",
    ("PATCH", "/settings/goals/{goal_id}"): "goals",
    ("DELETE", "/settings/goals/{goal_id}"): "goals",
    ("POST", "/settings/goals/{goal_id}/restore"): "goals",
}

# A route under one of these belongs to the epic and must be in FUP_ROUTES.
FUP_PREFIXES = (
    "/follow-ups",
    "/settings/calendar",
    "/settings/follow-ups",
    "/settings/dashboard",
    "/settings/goals",
    "/calendar",
    "/outreach-events",
    "/tasks",
    "/notifications",
    "/dashboard",
)
FUP_SUFFIXES = ("/outreach", "/outreach-log")
# Under a FUP prefix but not the epic's: the member's Microsoft 365 calendar (Kalender,
# #127), whose isolation the general contract (tests/integration/isolation) checks.
NOT_FUP: frozenset[tuple[str, str]] = frozenset(
    {("PUT", "/calendar/share"), ("POST", "/calendar/disconnect")}
)

# Every FUP worker job: per-organization jobs, and sweeps with the job they fan out to.
FUP_JOB_MODULES = ("crm.worker.jobs.follow_ups", "crm.worker.jobs.notifications")
PER_ORG_JOBS: dict[str, Callable[..., Awaitable[Any]]] = {
    "compute_follow_up_due": compute_follow_up_due,
    "generate_daily_notifications_for_org": generate_daily_notifications_for_org,
}
SWEEPS: dict[str, str] = {
    "compute_follow_up_due_sweep": "compute_follow_up_due",
    "generate_daily_notifications": "generate_daily_notifications_for_org",
}


def _fup_routes(app: FastAPI) -> dict[tuple[str, str], Any]:
    found = {}
    for route, meta in iter_org_endpoints(app):
        path = route.path.removeprefix(ORG)
        key = (meta.method, path)
        if key in NOT_FUP:
            continue
        if path.startswith(FUP_PREFIXES) or path.endswith(FUP_SUFFIXES):
            found[key] = meta
    return found


# --- the registry is complete ---------------------------------------------------------------


def test_every_fup_route_is_in_the_registry(app: FastAPI) -> None:
    found = _fup_routes(app)
    missing = sorted(set(found) - set(FUP_ROUTES))
    gone = sorted(set(FUP_ROUTES) - set(found))
    assert missing == [], f"FUP routes missing from FUP_ROUTES: {missing}"
    assert gone == [], f"FUP_ROUTES lists routes the app no longer has: {gone}"
    routes = {
        (meta.method, route.path.removeprefix(ORG)) for route, meta in iter_org_endpoints(app)
    }
    assert routes >= NOT_FUP, f"NOT_FUP lists routes the app no longer has: {NOT_FUP - routes}"


def test_every_fup_route_has_a_fixture_or_is_probed_here(app: FastAPI) -> None:
    for key, meta in _fup_routes(app).items():
        if callable(meta.isolation):
            continue
        assert meta.isolation == NO_RECORD_INPUT and (meta.reason or "").strip(), key
        if meta.method != "GET":
            assert key in OPT_OUT_PROBES, f"{key}: a write without a fixture needs a probe here"


def test_every_fup_job_is_in_the_registry() -> None:
    found = {spec_of(f).name: spec_of(f) for f in FUNCTIONS if f.__module__ in FUP_JOB_MODULES}
    assert set(found) == set(PER_ORG_JOBS) | set(SWEEPS)
    for name in PER_ORG_JOBS:
        assert found[name].org_scoped, f"{name} runs per organization and must be org-scoped"
    for sweep, per_org in SWEEPS.items():
        assert not found[sweep].org_scoped and found[per_org].org_scoped, sweep


# --- routes that take no id in the path, probed with B's ids ----------------------------------

Probe = Callable[[IsolationFixtures, httpx.AsyncClient], Awaitable[dict[str, Any]]]


async def _json(client: httpx.AsyncClient, url: str) -> Any:
    response = await client.get(url)
    assert response.status_code == 200, (url, response.text)
    return response.json()


async def _calendar(f: IsolationFixtures, c: httpx.AsyncClient) -> dict[str, Any]:
    current = await _json(c, f"/api/o/{f.a.slug}/settings/calendar")
    return {
        "json": {
            "working_weekdays": current["working_weekdays"],
            "expected_updated_at": current.get("updated_at"),
        }
    }


async def _range(f: IsolationFixtures, c: httpx.AsyncClient) -> dict[str, Any]:
    return {"json": {"start_date": "2027-07-12", "end_date": "2027-07-16", "label": "Sommarstängt"}}


async def _task(f: IsolationFixtures, c: httpx.AsyncClient) -> dict[str, Any]:
    # A task in A linked to B's company: refused, nothing written anywhere.
    return {
        "json": {
            "title": "Ring tillbaka",
            "links": [{"entity_type": "company", "id": str(f.b.company.id)}],
        },
        "refused": True,
    }


async def _preferences(f: IsolationFixtures, c: httpx.AsyncClient) -> dict[str, Any]:
    current = await _json(c, f"/api/o/{f.a.slug}/notifications/preferences")
    rows = current["preferences"]
    return {
        "json": {"preferences": [{"type": p["type"], "enabled": not p["enabled"]} for p in rows]}
    }


async def _nothing(f: IsolationFixtures, c: httpx.AsyncClient) -> dict[str, Any]:
    return {}


OPT_OUT_PROBES: dict[tuple[str, str], Probe] = {
    ("PUT", "/settings/calendar"): _calendar,
    ("POST", "/settings/calendar/ranges"): _range,
    ("POST", "/follow-ups/recompute"): _nothing,
    ("POST", "/tasks"): _task,
    ("PUT", "/notifications/preferences"): _preferences,
    ("POST", "/notifications/read-all"): _nothing,
}

# GET routes taking ids or filters in the query string: B's ids give nothing of B.
QUERY_PROBES: dict[tuple[str, str], Callable[[IsolationFixtures], dict[str, str]]] = {
    ("GET", "/tasks"): lambda f: {"company_id": str(f.b.company.id)},
    ("GET", "/follow-ups"): lambda f: {"contact_id": str(f.b.follow_up.contact_id)},
    ("GET", "/follow-ups/recompute/status"): lambda f: {"batch_id": str(uuid.uuid4())},
}


async def test_routes_without_record_ids_never_reach_another_organization(
    app: FastAPI,
    iso: IsolationFixtures,
    client_as: ClientFactory,
    owner_conn: AppConnection,
) -> None:
    # A member of both organizations, in A's context: only the slug decides.
    client = await client_as(iso.users["ab_admin"])
    origin = {"origin": str(client.base_url).rstrip("/")}
    problems: list[str] = []
    for (method, path), probe in [*OPT_OUT_PROBES.items(), *_query_probes(iso)]:
        spec = await probe(iso, client)
        before = await snapshot(owner_conn, iso.b.org_id)
        response = await client.request(
            method,
            f"{ORG}{path}".format(org_slug=iso.a.slug),
            json=spec.get("json"),
            params=spec.get("params"),
            headers=origin,
        )
        after = await snapshot(owner_conn, iso.b.org_id)
        label = f"{method} {path}"
        if response.status_code >= 500:
            problems.append(f"{label}: {response.status_code}")
        if spec.get("refused") and response.status_code < 400:
            problems.append(f"{label}: accepted another organization's id ({response.status_code})")
        if spec.get("may_404") and response.status_code == 404:
            pass
        elif not spec.get("refused") and response.status_code >= 400:
            problems.append(
                f"{label}: the probe itself failed, {response.status_code} {response.text}"
            )
        changed = _diff(before, after)
        if changed:
            problems.append(f"{label}: changed organization B's {', '.join(changed)}")
        leaked = [v for v in iso.b.identifiers() if v in response.text]
        if leaked:
            problems.append(f"{label}: returned B's ids {sorted(leaked)}")
    assert problems == []


def _query_probes(f: IsolationFixtures) -> list[tuple[tuple[str, str], Probe]]:
    def probe(params: dict[str, str]) -> Probe:
        async def run(_f: IsolationFixtures, _c: httpx.AsyncClient) -> dict[str, Any]:
            return {"params": params, "may_404": True}

        return run

    return [(key, probe(make(f))) for key, make in QUERY_PROBES.items()]


# --- aggregates: B grows by orders of magnitude, A's numbers do not move ----------------------

AGGREGATES = (
    "/dashboard/kpis",
    "/dashboard/pipeline",
    "/dashboard/overdue-by-member",
    "/dashboard/reply-rate",
    "/dashboard/lead-sources",
    "/dashboard/funnel",
    "/dashboard/goals",
    "/follow-ups/queue",
    "/notifications/summary",
    "/tasks",
)


async def _grow(owner: AppConnection, f: IsolationFixtures, member: uuid.UUID) -> None:
    """Organization B gets a won deal worth a hundred billion kronor, 50 overdue
    follow-ups, 50 outreach events this week, an overdue task and an unread notification
    for the member of both organizations."""
    b = f.b
    async with in_context(owner, org_id=b.org_id):
        cur = await owner.execute(
            "select s.id, s.pipeline_id from pipeline_stages s where s.organization_id = %s"
            " and s.deleted_at is null order by s.category = 'won' desc, s.position limit 1",
            (b.org_id,),
        )
        stage = await cur.fetchone()
        assert stage is not None
        await owner.execute(
            "insert into deals (organization_id, name, pipeline_id, stage_id, currency,"
            " amount_minor, position, owner_user_id)"
            " values (%s, 'Jätteaffär', %s, %s, 'SEK', 10000000000000, 'zz', %s)",
            (b.org_id, stage["pipeline_id"], stage["id"], member),
        )
        for n in range(50):
            cur = await owner.execute(
                "insert into people (organization_id, first_name, last_name, outreach_status)"
                " values (%s, 'Örjan', %s, 'contacted') returning id",
                (b.org_id, f"Åkesson {n}"),
            )
            person = await cur.fetchone()
            assert person is not None
            await owner.execute(
                "insert into outreach_events (organization_id, contact_id, type, occurred_at,"
                " source, recipient_role, user_id) values (%s, %s, 'sent', %s, 'manual', 'to', %s)",
                (b.org_id, person["id"], datetime.now(UTC), member),
            )
            await owner.execute(
                "insert into follow_ups (organization_id, contact_id, owner_user_id, kind,"
                " due_date, original_due_date) values (%s, %s, %s, 'manual',"
                " current_date - 5, current_date - 5)",
                (b.org_id, person["id"], member),
            )
        cur = await owner.execute(
            "insert into tasks (organization_id, title, due_date, status, assignee_user_id)"
            " values (%s, 'Förfallen uppgift', current_date - 2, 'todo', %s) returning id",
            (b.org_id, member),
        )
        task = await cur.fetchone()
        assert task is not None
        await owner.execute(
            "insert into task_links (organization_id, task_id, company_id) values (%s, %s, %s)",
            (b.org_id, task["id"], b.company.id),
        )
        await owner.execute(
            "insert into notifications (organization_id, recipient_user_id, type, params,"
            " link_path, dedupe_key) values (%s, %s, 'daily_summary',"
            " '{\"due\": 50, \"overdue\": 50, \"tasks\": 1}', '/follow-ups', 'summary:grow')",
            (b.org_id, member),
        )


async def test_aggregates_in_one_organization_ignore_the_other(
    iso: IsolationFixtures,
    client_as: ClientFactory,
    owner_conn: AppConnection,
) -> None:
    member = iso.users["ab_admin"]
    client = await client_as(member)

    async def read(slug: str) -> dict[str, Any]:
        return {path: await _json(client, f"/api/o/{slug}{path}") for path in AGGREGATES}

    a_before, b_before = await read(iso.a.slug), await read(iso.b.slug)
    await _grow(owner_conn, iso, member)
    a_after, b_after = await read(iso.a.slug), await read(iso.b.slug)

    assert a_after == a_before
    # Not vacuous: the same reads in B see the growth.
    moved = [path for path in AGGREGATES if b_after[path] != b_before[path]]
    assert set(moved) >= {
        "/dashboard/kpis",
        "/dashboard/overdue-by-member",
        "/follow-ups/queue",
        "/notifications/summary",
        "/tasks",
    }, moved


# --- jobs ------------------------------------------------------------------------------------


@pytest.fixture
async def db(test_database: HarnessDatabase) -> AsyncIterator[Database]:
    database = Database(test_database.app_url)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


@pytest.mark.parametrize("name", sorted(PER_ORG_JOBS))
async def test_each_per_organization_job_changes_nothing_in_another(
    name: str,
    iso: IsolationFixtures,
    owner_conn: AppConnection,
    db: Database,
) -> None:
    await _grow(owner_conn, iso, iso.users["ab_admin"])  # work the job could wrongly do in B
    await assert_job_isolated(owner_conn, PER_ORG_JOBS[name], {"db": db}, org_a=iso.a, org_b=iso.b)
