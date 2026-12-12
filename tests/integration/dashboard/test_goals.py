"""Mål (#99): the goal widgets on Översikt (secured value by contribution type, I pipeline,
other currencies, the Papperskorg, reached and ended goals, a goal for one pipeline) and
Inställningar → Mål (permissions, validation, stale saves, archive and restore with their
history and audit rows), with organization B seeded with much larger amounts."""

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Any

import httpx
import pytest

from crm.core import clock
from integration.conftest import AppConnection, HarnessDatabase
from integration.dashboard.test_pipeline import add_deal, seeded_org, stage_ids
from integration.tenancy import in_context, sign_in
from integration.test_members import Org, as_user

pytestmark = pytest.mark.integration

# Tuesday 8 December 2026, 10:00 in Stockholm.
NOW = datetime(2026, 12, 8, 9, 0, tzinfo=UTC)
KR = 100
SEASON = {"period_start": "2026-07-01", "period_end": "2027-06-30"}


@pytest.fixture
def frozen() -> Iterator[None]:
    with clock.freeze(NOW):
        yield


def goals_url(org: Org, suffix: str = "") -> str:
    return f"/api/o/{org.slug}/settings/goals{suffix}"


async def create_goal(client: httpx.AsyncClient, org: Org, **values: Any) -> dict[str, Any]:
    body = {"name": "Sponsring säsong 2026/27", **SEASON, "target_amount_minor": 600_000 * KR}
    response = await client.post(goals_url(org), json={**body, **values})
    assert response.status_code == 201, response.text
    goal: dict[str, Any] = response.json()["goal"]
    return goal


async def widgets(client: httpx.AsyncClient, org: Org) -> dict[str, dict[str, Any]]:
    response = await client.get(f"/api/o/{org.slug}/dashboard/goals")
    assert response.status_code == 200, response.text
    return {goal["name"]: goal for goal in response.json()["goals"]}


async def contribute(
    owner: AppConnection, org: Org, deal: uuid.UUID, type_: str, kr: int, *, deleted: bool = False
) -> None:
    async with in_context(owner, org_id=org.id):
        await owner.execute(
            "insert into deal_contributions (organization_id, deal_id, type, description,"
            " estimated_value_minor, position, deleted_at)"
            " values (%s, %s, %s, 'Bidrag', %s, 1, case when %s then now() end)",
            (org.id, deal, type_, kr * KR, deleted),
        )


async def set_expected_close(owner: AppConnection, org: Org, deal: uuid.UUID, day: date) -> None:
    async with in_context(owner, org_id=org.id):
        await owner.execute("update deals set expected_close_date = %s where id = %s", (day, deal))


IN_PERIOD = datetime(2026, 10, 1, 10, 0, tzinfo=UTC)
LATER_IN_PERIOD = datetime(2026, 11, 15, 10, 0, tzinfo=UTC)
BEFORE_PERIOD = datetime(2026, 6, 15, 10, 0, tzinfo=UTC)


async def season(owner: AppConnection, org: Org, scale: int = 1) -> None:
    """The issue's fixture: 300 000 kr money and 112 000 kr products won inside the
    season, 50 000 kr won before it, plus what must never count."""
    s = await stage_ids(owner, org)
    won, quote = s["won"], s["quote_sent"]
    await add_deal(owner, org, won, 200_000 * KR * scale, closed_at=IN_PERIOD, name="Kontant")
    mixed = await add_deal(
        owner, org, won, 212_000 * KR * scale, closed_at=LATER_IN_PERIOD, name="Blandat"
    )
    await contribute(owner, org, mixed, "money", 100_000 * scale)
    await contribute(owner, org, mixed, "product", 112_000 * scale)
    # A contribution in the Papperskorg never counts.
    await contribute(owner, org, mixed, "service", 999_000 * scale, deleted=True)
    await add_deal(owner, org, won, 50_000 * KR * scale, closed_at=BEFORE_PERIOD, name="Förra")
    await add_deal(owner, org, won, 70_000 * KR, currency="EUR", closed_at=IN_PERIOD)
    await add_deal(owner, org, won, 30_000 * KR, currency="EUR", closed_at=IN_PERIOD)
    await add_deal(owner, org, won, 900_000 * KR, closed_at=IN_PERIOD, deleted=True)
    # I pipeline: 100 000 kr at 50 %; one expected after the season does not count.
    await add_deal(owner, org, quote, 100_000 * KR * scale, probability=50)
    late = await add_deal(owner, org, quote, 800_000 * KR, probability=90)
    await set_expected_close(owner, org, late, date(2027, 9, 1))


async def test_the_widget_shows_secured_value_split_by_type(
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    test_database: HarnessDatabase,
    frozen: None,
) -> None:
    org = await seeded_org(owner_conn, test_database, "Målbolaget AB")
    other = await seeded_org(owner_conn, test_database, "Större AB")
    await season(owner_conn, org)
    # Organization B: ten times as much, and a goal with the same name.
    await season(owner_conn, other, scale=10)
    await sign_in(app_conn, client, other.admin)
    await create_goal(client, other)

    await as_user(app_conn, client, org.admin)
    goal = await create_goal(client, org)
    assert goal["currency"] == "SEK" and goal["include_in_kind"] and goal["show_on_dashboard"]

    await as_user(app_conn, client, org.reader)
    widget = (await widgets(client, org))["Sponsring säsong 2026/27"]
    assert widget["secured_minor"] == 412_000 * KR
    assert widget["segments"] == {
        "money": 300_000 * KR,
        "product": 112_000 * KR,
        "service": 0,
        "discount": 0,
    }
    assert widget["percent"] == 69
    assert widget["remaining_minor"] == 188_000 * KR
    assert widget["in_pipeline_minor"] == 50_000 * KR
    assert widget["other_currency"] == [{"currency": "EUR", "count": 2}]
    assert widget["status"] == "active"
    # 8 December 2026 to 30 June 2027, today included.
    assert widget["days_left"] == 205
    assert [(d["name"], d["value_minor"], d["closed_on"]) for d in widget["latest"]] == [
        ("Blandat", 212_000 * KR, "2026-11-15"),
        ("Kontant", 200_000 * KR, "2026-10-01"),
    ]

    # "Räkna med produkter, tjänster och rabatter" off: money only.
    await as_user(app_conn, client, org.admin)
    response = await client.patch(
        goals_url(org, f"/{goal['id']}"),
        json={"include_in_kind": False, "expected_updated_at": goal["updated_at"]},
    )
    assert response.status_code == 200, response.text
    widget = (await widgets(client, org))["Sponsring säsong 2026/27"]
    assert widget["secured_minor"] == 300_000 * KR
    assert widget["percent"] == 50
    assert widget["include_in_kind"] is False
    assert [d["value_minor"] for d in widget["latest"]] == [100_000 * KR, 200_000 * KR]


async def test_reached_ended_upcoming_and_one_pipeline(
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    test_database: HarnessDatabase,
    frozen: None,
) -> None:
    org = await seeded_org(owner_conn, test_database, "Nått AB")
    await season(owner_conn, org)
    await sign_in(app_conn, client, org.admin)
    await create_goal(client, org, name="Nått", target_amount_minor=368_000 * KR)
    await create_goal(
        client,
        org,
        name="Förra säsongen",
        period_start="2025-07-01",
        period_end="2026-06-30",
        target_amount_minor=100_000 * KR,
    )
    await create_goal(
        client,
        org,
        name="Nästa säsong",
        period_start="2027-07-01",
        period_end="2028-06-30",
    )
    await create_goal(client, org, name="Dold", show_on_dashboard=False)

    # A sponsorship pipeline of its own, with a deal won in the season.
    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "insert into pipelines (organization_id, name, kind, currency, position)"
            " values (%s, 'Sponsring', 'sponsorship', 'SEK', 9) returning id",
            (org.id,),
        )
        pipeline = await cur.fetchone()
        assert pipeline is not None
        cur = await owner_conn.execute(
            "insert into pipeline_stages (organization_id, pipeline_id, key, name, category,"
            " position) values (%s, %s, 'klar', 'Klar', 'won', 0) returning id",
            (org.id, pipeline["id"]),
        )
        stage = await cur.fetchone()
    assert stage is not None
    await add_deal(owner_conn, org, stage["id"], 40_000 * KR, closed_at=IN_PERIOD)
    await create_goal(client, org, name="Bara sponsring", pipeline_id=str(pipeline["id"]))

    shown = await widgets(client, org)
    assert "Dold" not in shown
    reached = shown["Nått"]
    # 412 000 + the sponsorship pipeline's 40 000 of 368 000.
    assert reached["secured_minor"] == 452_000 * KR
    assert reached["percent"] == 123
    assert reached["remaining_minor"] == 0
    ended = shown["Förra säsongen"]
    assert ended["status"] == "ended" and ended["days_left"] is None
    assert ended["secured_minor"] == 50_000 * KR
    assert ended["in_pipeline_minor"] == 0
    upcoming = shown["Nästa säsong"]
    assert upcoming["status"] == "upcoming" and upcoming["secured_minor"] == 0
    only = shown["Bara sponsring"]
    assert only["pipeline"] == {"id": str(pipeline["id"]), "name": "Sponsring"}
    assert only["secured_minor"] == 40_000 * KR
    assert only["other_currency"] == []
    # The current goals come first, the ended one last.
    assert list(shown)[-1] == "Förra säsongen"


async def test_settings_permissions_validation_stale_saves_archive_and_history(
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    test_database: HarnessDatabase,
    frozen: None,
) -> None:
    org = await seeded_org(owner_conn, test_database, "Inställt AB")
    other = await seeded_org(owner_conn, test_database, "Annat AB")
    async with in_context(owner_conn, org_id=other.id):
        cur = await owner_conn.execute(
            "select id from pipelines where organization_id = %s", (other.id,)
        )
        foreign = await cur.fetchone()
    assert foreign is not None

    await sign_in(app_conn, client, org.admin)
    base = {"name": "Mål", **SEASON, "target_amount_minor": 100 * KR}
    for change, field, reason in (
        ({"period_end": "2026-06-30"}, "period_end", "before_start"),
        ({"target_amount_minor": 0}, "target_amount_minor", "range"),
        ({"name": "x" * 101}, "name", "length"),
        ({"name": "   "}, "name", "length"),
        ({"pipeline_id": str(foreign["id"])}, "pipeline_id", "not_found"),
    ):
        response = await client.post(goals_url(org), json={**base, **change})
        assert response.status_code == 422, (change, response.text)
        error = response.json()["error"]
        assert (error["code"], error["field"], error["reason"]) == ("invalid_field", field, reason)
    response = await client.post(goals_url(org), json={**base, "organization_id": str(other.id)})
    assert response.status_code == 422
    response = await client.get(goals_url(org))
    assert response.json()["goals"] == []

    goal = await create_goal(client, org, name="Vunnet Q1 2027")
    first = await client.patch(
        goals_url(org, f"/{goal['id']}"),
        json={"target_amount_minor": 700_000 * KR, "expected_updated_at": goal["updated_at"]},
    )
    assert first.status_code == 200, first.text
    stale = await client.patch(
        goals_url(org, f"/{goal['id']}"),
        json={"name": "Gammalt", "expected_updated_at": goal["updated_at"]},
    )
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "stale_write"

    # Every member reads; only admins write.
    for user in (org.member, org.reader):
        await as_user(app_conn, client, user)
        listed = (await client.get(goals_url(org))).json()
        assert [g["name"] for g in listed["goals"]] == ["Vunnet Q1 2027"]
        assert listed["can_edit"] is False
        for method, suffix, body in (
            ("POST", "", base),
            ("PATCH", f"/{goal['id']}", {"name": "X", "expected_updated_at": goal["updated_at"]}),
            ("DELETE", f"/{goal['id']}", None),
            ("POST", f"/{goal['id']}/restore", None),
        ):
            response = await client.request(method, goals_url(org, suffix), json=body)
            assert response.status_code == 403, (user, method, suffix, response.text)

    await as_user(app_conn, client, org.admin)
    assert (await client.delete(goals_url(org, f"/{goal['id']}"))).status_code == 204
    assert (await client.delete(goals_url(org, f"/{goal['id']}"))).status_code == 404
    assert (await client.get(goals_url(org))).json()["goals"] == []
    assert await widgets(client, org) == {}
    archived = (await client.get(goals_url(org), params={"include_archived": True})).json()
    assert [g["archived_at"] is not None for g in archived["goals"]] == [True]
    restored = await client.post(goals_url(org, f"/{goal['id']}/restore"))
    assert restored.status_code == 200, restored.text
    assert restored.json()["goal"]["archived_at"] is None
    assert list(await widgets(client, org)) == ["Vunnet Q1 2027"]

    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            "select action, field from record_events where entity_type = 'org_goal'"
            " and entity_id = %s order by occurred_at, id",
            (uuid.UUID(goal["id"]),),
        )
        events = [(r["action"], r["field"]) for r in await cur.fetchall()]
        cur = await owner_conn.execute(
            "select action, metadata from audit_log where organization_id = %s"
            " and action like 'goal.%%' and target_id = %s order by occurred_at, id",
            (org.id, uuid.UUID(goal["id"])),
        )
        audit = [(r["action"], r["metadata"]) for r in await cur.fetchall()]
    assert events[0][0] == "created"
    assert ("updated", "target_amount_minor") in events
    assert [a for a, _ in events if a in ("deleted", "restored")] == ["deleted", "restored"]
    assert [a for a, _ in audit] == [
        "goal.created",
        "goal.updated",
        "goal.archived",
        "goal.restored",
    ]
    assert audit[1][1] == {"fields": ["target_amount_minor"]}


async def test_another_organizations_goal_is_not_found(
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    test_database: HarnessDatabase,
    frozen: None,
) -> None:
    org = await seeded_org(owner_conn, test_database, "A-laget AB")
    other = await seeded_org(owner_conn, test_database, "B-laget AB")
    await sign_in(app_conn, client, other.admin)
    theirs = await create_goal(client, other, name="Deras mål")

    await as_user(app_conn, client, org.admin)
    url = goals_url(org, f"/{theirs['id']}")
    patch = await client.patch(
        url, json={"name": "Kapat", "expected_updated_at": theirs["updated_at"]}
    )
    assert patch.status_code == 404
    assert (await client.delete(url)).status_code == 404
    assert (await client.post(f"{url}/restore")).status_code == 404
    assert (await client.get(goals_url(org))).json()["goals"] == []
    assert await widgets(client, org) == {}

    await as_user(app_conn, client, other.admin)
    assert list(await widgets(client, other)) == ["Deras mål"]
