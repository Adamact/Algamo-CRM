"""Follow-up actions (#91) over the API: snooze, skip, complete, mark as replied, reassign,
note, final-review decisions, manual reminders, undo, the concurrency token and isolation
between two organizations."""

import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from crm.core import clock
from crm.follow_ups import events
from integration.conftest import AppConnection
from integration.follow_ups.test_engine import World, build_world, follow_ups
from integration.follow_ups.test_outreach_log_api import as_user, slug_of, timeline
from integration.tenancy import add_member, create_user, in_context

pytestmark = pytest.mark.integration

# Monday 30 November 2026, 09:00 in Stockholm; and the Wednesday before Christmas.
MONDAY = datetime(2026, 11, 30, 8, 0, tzinfo=UTC)
WEDNESDAY_23_DEC = datetime(2026, 12, 23, 9, 0, tzinfo=UTC)


@pytest.fixture
async def world(owner_conn: AppConnection) -> World:
    return await build_world(owner_conn)


class Api:
    """The signed-in member's calls against one organization."""

    def __init__(self, client: httpx.AsyncClient, slug: str) -> None:
        self.client = client
        self.base = f"/api/o/{slug}"

    async def post(self, path: str, body: dict[str, Any] | None = None) -> httpx.Response:
        return await self.client.post(f"{self.base}{path}", json=body or {})

    async def log_outreach(self, contact: uuid.UUID, channel: str = "phone") -> dict[str, Any]:
        response = await self.post(f"/people/{contact}/outreach-log", {"channel": channel})
        assert response.status_code == 200, response.text
        follow_up = response.json()["follow_up"]
        assert follow_up is not None
        return await self.get(uuid.UUID(follow_up["id"]), contact)

    async def get(self, follow_up_id: uuid.UUID, contact: uuid.UUID) -> dict[str, Any]:
        response = await self.client.get(
            f"{self.base}/follow-ups", params={"contact_id": str(contact)}
        )
        assert response.status_code == 200, response.text
        return next(f for f in response.json()["follow_ups"] if f["id"] == str(follow_up_id))

    async def act(self, follow_up: dict[str, Any], action: str, **body: Any) -> httpx.Response:
        return await self.post(
            f"/follow-ups/{follow_up['id']}/{action}",
            {"expected_updated_at": follow_up["updated_at"], **body},
        )


@pytest.fixture
async def api(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> Api:
    await as_user(app_conn, client, world.member)
    return Api(client, await slug_of(owner_conn, world.org))


async def _row(owner: AppConnection, org: uuid.UUID, follow_up_id: str | uuid.UUID) -> dict:
    async with in_context(owner, org_id=org):
        cur = await owner.execute("select * from follow_ups where id = %s", (follow_up_id,))
        row = await cur.fetchone()
    assert row is not None
    return row


async def _history(owner: AppConnection, org: uuid.UUID, follow_up_id: str) -> list[tuple]:
    async with in_context(owner, org_id=org):
        cur = await owner.execute(
            "select field, old_value, new_value, actor_user_id from record_events"
            " where entity_type = 'follow_up' and entity_id = %s and action = 'updated'"
            " order by occurred_at, id",
            (follow_up_id,),
        )
        return [
            (r["field"], r["old_value"], r["new_value"], r["actor_user_id"])
            for r in await cur.fetchall()
        ]


# --- snooze -------------------------------------------------------------------------------


async def test_imorgon_before_christmas_lands_on_the_first_working_day_after_it(
    api: Api,
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    world: World,
) -> None:
    with clock.freeze(WEDNESDAY_23_DEC):
        # A session from "today" would have expired by then: sign in on that day.
        await as_user(app_conn, client, world.member)
        follow_up = await api.log_outreach(world.cilla)
        assert follow_up["due_date"] == "2027-01-04"
        # Due today, so "Imorgon" counts from today.
        due_today = await api.act(follow_up, "snooze", date="2026-12-23")
        assert due_today.status_code == 200, due_today.text
        response = await api.act(due_today.json()["follow_up"], "snooze", preset="tomorrow")
    assert response.status_code == 200, response.text
    snoozed = response.json()["follow_up"]
    # Julafton, juldagen, annandag jul and a weekend: Monday 28 December.
    assert snoozed["due_date"] == "2026-12-28"
    assert snoozed["original_due_date"] == "2027-01-04"
    assert (snoozed["snooze_count"], snoozed["manually_rescheduled"]) == (2, True)
    assert response.json()["undo_token"] and response.json()["undo_seconds"] == 10
    row = await _row(owner_conn, world.org, follow_up["id"])
    # Rescheduled by hand: the recompute job (#88) leaves it alone.
    assert row["manually_rescheduled"] is True and row["needs_recompute"] is False
    assert ("due_date", "2026-12-23", "2026-12-28", world.member) in await _history(
        owner_conn, world.org, follow_up["id"]
    )


async def test_snooze_presets_dates_and_days_off(api: Api, world: World) -> None:
    with clock.freeze(MONDAY):
        logged = await api.log_outreach(world.cilla)
        follow_up = (await api.act(logged, "snooze", date="2026-11-30")).json()["follow_up"]
        two = await api.act(follow_up, "snooze", preset="two_working_days")
        assert two.json()["follow_up"]["due_date"] == "2026-12-02"
        # Overdue by then? No: due Wednesday, so the next week after it.
        week = await api.act(two.json()["follow_up"], "snooze", preset="next_week")
        assert week.json()["follow_up"]["due_date"] == "2026-12-07"
        assert week.json()["follow_up"]["snooze_count"] == 3
        current = week.json()["follow_up"]

        past = await api.act(current, "snooze", date="2026-11-29")
        far = await api.act(current, "snooze", date="2027-12-01")
        both = await api.act(current, "snooze", date="2026-12-10", preset="tomorrow")
        neither = await api.act(current, "snooze")
        for refused in (past, far, both, neither):
            assert refused.status_code == 422, refused.text
        assert past.json()["error"]["reason"] == "in_the_past"
        assert far.json()["error"]["reason"] == "too_far_ahead"

        # Julafton is a day off: the API asks, and accepts a confirmed choice.
        asks = await api.act(current, "snooze", date="2026-12-24")
        assert asks.status_code == 409 and asks.json()["error"]["code"] == "non_working_day"
        assert asks.json()["error"]["date"] == "2026-12-24"
        assert asks.json()["error"]["kind"] is not None
        confirmed = await api.act(current, "snooze", date="2026-12-24", confirm_non_working=True)
        assert confirmed.status_code == 200
        assert confirmed.json()["follow_up"]["due_date"] == "2026-12-24"
        working = await api.act(confirmed.json()["follow_up"], "snooze", date="2026-12-10")
        assert working.json()["follow_up"]["due_date"] == "2026-12-10"


async def test_presets_never_move_an_upcoming_follow_up_earlier(api: Api, world: World) -> None:
    """#349: each preset counts from the due date of a follow-up that is not due yet."""
    with clock.freeze(MONDAY):
        logged = await api.log_outreach(world.cilla)
        # Due Thursday 10 December, ten days ahead.
        upcoming = (await api.act(logged, "snooze", date="2026-12-10")).json()["follow_up"]
        dates = {}
        for preset in ("tomorrow", "two_working_days", "next_week"):
            response = await api.act(upcoming, "snooze", preset=preset)
            assert response.status_code == 200, response.text
            dates[preset] = response.json()["follow_up"]["due_date"]
            undo = await api.post(f"/follow-ups/undo/{response.json()['undo_token']}")
            assert undo.status_code == 200, undo.text
            upcoming = await api.get(uuid.UUID(upcoming["id"]), world.cilla)
    assert dates == {
        "tomorrow": "2026-12-11",
        "two_working_days": "2026-12-14",
        "next_week": "2026-12-14",
    }


async def test_snooze_dates_shows_where_each_preset_leads(
    api: Api, client: httpx.AsyncClient
) -> None:
    async def dates(**params: str) -> dict[str, str]:
        response = await client.get(f"{api.base}/calendar/snooze-dates", params=params)
        assert response.status_code == 200, response.text
        return response.json()

    with clock.freeze(MONDAY):
        from_today = {
            "tomorrow": "2026-12-01",
            "two_working_days": "2026-12-02",
            "next_week": "2026-12-07",
        }
        assert await dates() == from_today
        assert await dates(due="2026-11-20") == from_today  # overdue: from today
        assert await dates(due="2026-11-30") == from_today  # due today
        assert await dates(due="2026-12-10") == {
            "tomorrow": "2026-12-11",
            "two_working_days": "2026-12-14",
            "next_week": "2026-12-14",
        }
        # Annandag jul, a weekend and nyårsdagen around the turn of the year.
        assert await dates(due="2026-12-23") == {
            "tomorrow": "2026-12-28",
            "two_working_days": "2026-12-29",
            "next_week": "2026-12-28",
        }
        refused = await client.get(
            f"{api.base}/calendar/snooze-dates", params={"due": "0001-01-01"}
        )
        assert refused.status_code == 422


# --- skip ---------------------------------------------------------------------------------


async def test_skip_this_attempt_schedules_the_next_one_from_today(
    api: Api, owner_conn: AppConnection, world: World
) -> None:
    with clock.freeze(MONDAY):
        follow_up = await api.log_outreach(world.cilla)
        response = await api.act(
            follow_up, "skip", mode="next_attempt", reason="  ringde   istället "
        )
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["follow_up"]["status"], body["follow_up"]["resolution"]) == ("skipped", "skipped")
    assert body["follow_up"]["resolution_note"] == "ringde istället"
    # Four working days from today (Monday): Friday.
    assert body["created"]["kind"] == "no_reply" and body["created"]["attempt_number"] == 2
    assert body["created"]["due_date"] == "2026-12-04"
    assert body["created"]["owner_user_id"] == follow_up["owner_user_id"]
    rows = await follow_ups(owner_conn, world.org, world.cilla)
    assert [(r["status"], r["attempt_number"]) for r in rows] == [("skipped", 1), ("open", 2)]


async def test_skipping_the_last_attempt_asks_for_a_final_review(
    api: Api, owner_conn: AppConnection, world: World
) -> None:
    with clock.freeze(MONDAY):
        current = await api.log_outreach(world.cilla)
        for _ in range(3):
            response = await api.act(current, "skip", mode="next_attempt")
            assert response.status_code == 200, response.text
            current = response.json()["created"]
    # The organization's maximum is three follow-ups: the fourth is a review.
    assert (current["kind"], current["attempt_number"]) == ("final_review", 4)


async def test_end_the_sequence_creates_nothing_more(
    api: Api, owner_conn: AppConnection, world: World
) -> None:
    with clock.freeze(MONDAY):
        follow_up = await api.log_outreach(world.cilla)
        response = await api.act(follow_up, "skip", mode="end_sequence", reason="Tackade nej")
    assert response.status_code == 200 and response.json()["created"] is None
    rows = await follow_ups(owner_conn, world.org, world.cilla)
    assert [(r["status"], r["resolution"], r["resolution_note"]) for r in rows] == [
        ("skipped", "skipped", "Tackade nej")
    ]


# --- complete -----------------------------------------------------------------------------


async def test_done_with_a_next_follow_up_records_the_outreach_and_schedules_it(
    api: Api, owner_conn: AppConnection, world: World
) -> None:
    with clock.freeze(MONDAY):
        follow_up = await api.log_outreach(world.cilla, channel="email")
        missing_channel = await api.act(follow_up, "complete")
        assert missing_channel.status_code == 422
        response = await api.act(follow_up, "complete", channel="linkedin", schedule_next=True)
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["follow_up"]["status"], body["follow_up"]["resolution"]) == ("done", "sent")
    assert (body["created"]["attempt_number"], body["created"]["due_date"]) == (2, "2026-12-04")
    async with in_context(owner_conn, org_id=world.org):
        cur = await owner_conn.execute(
            "select channel, source, type, fulfilled_follow_up_id, user_id from outreach_events"
            " where organization_id = %s and contact_id = %s order by created_at",
            (world.org, world.cilla),
        )
        events_ = await cur.fetchall()
    assert events_[-1] == {
        "channel": "linkedin",
        "source": "manual",
        "type": "sent",
        "fulfilled_follow_up_id": uuid.UUID(follow_up["id"]),
        "user_id": world.member,
    }


async def test_done_without_a_next_follow_up_only_closes_it(
    api: Api, owner_conn: AppConnection, world: World
) -> None:
    with clock.freeze(MONDAY):
        follow_up = await api.log_outreach(world.cilla)
        response = await api.act(follow_up, "complete", schedule_next=False)
    assert response.status_code == 200, response.text
    assert response.json()["created"] is None
    assert response.json()["follow_up"]["resolution"] == "manual_done"
    rows = await follow_ups(owner_conn, world.org, world.cilla)
    assert [(r["status"], r["resolution"]) for r in rows] == [("done", "manual_done")]
    async with in_context(owner_conn, org_id=world.org):
        cur = await owner_conn.execute(
            "select count(*) as n from outreach_events where organization_id = %s"
            " and contact_id = %s",
            (world.org, world.cilla),
        )
        assert (await cur.fetchone())["n"] == 1  # only the outreach that started it


# --- replied ------------------------------------------------------------------------------


async def test_mark_replied_closes_the_sequence_and_the_contact_has_answered(
    api: Api, owner_conn: AppConnection, world: World
) -> None:
    with clock.freeze(MONDAY):
        follow_up = await api.log_outreach(world.anna)
        response = await api.act(follow_up, "mark-replied", channel="phone")
    assert response.status_code == 200, response.text
    assert (response.json()["follow_up"]["status"], response.json()["follow_up"]["resolution"]) == (
        "replied",
        "replied",
    )
    async with in_context(owner_conn, org_id=world.org):
        cur = await owner_conn.execute(
            "select outreach_status, last_reply_at from people where id = %s", (world.anna,)
        )
        person = await cur.fetchone()
        cur = await owner_conn.execute(
            "select type, channel, source from outreach_events where organization_id = %s"
            " and contact_id = %s and type = 'reply'",
            (world.org, world.anna),
        )
        assert await cur.fetchall() == [{"type": "reply", "channel": "phone", "source": "manual"}]
    assert person["outreach_status"] == "replied" and person["last_reply_at"] == MONDAY


# --- undo ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("action", "body", "creates"),
    [
        ("snooze", {"preset": "next_week"}, False),
        ("skip", {"mode": "next_attempt", "reason": "Ringde"}, True),
        ("skip", {"mode": "end_sequence"}, False),
        ("complete", {"channel": "phone", "schedule_next": True}, True),
        ("complete", {"schedule_next": False}, False),
        ("mark-replied", {}, False),
        ("reassign", {"owner": True}, False),
    ],
)
async def test_undo_puts_the_follow_up_back_and_removes_what_the_action_created(
    api: Api,
    owner_conn: AppConnection,
    world: World,
    action: str,
    body: dict[str, Any],
    creates: bool,
) -> None:
    if body.get("owner"):
        body = {"owner_user_id": str(world.other_member)}
    with clock.freeze(MONDAY):
        follow_up = await api.log_outreach(world.cilla)
        before = await _row(owner_conn, world.org, follow_up["id"])
        done = await api.act(follow_up, action, **body)
        assert done.status_code == 200, done.text
        assert (done.json()["created"] is not None) is creates
        token = done.json()["undo_token"]
        undone = await api.post(f"/follow-ups/undo/{token}")
        again = await api.post(f"/follow-ups/undo/{token}")
    assert undone.status_code == 200, undone.text
    assert again.status_code == 404  # a token works once
    after = await _row(owner_conn, world.org, follow_up["id"])
    for column in (
        "status",
        "resolution",
        "resolution_note",
        "due_date",
        "snooze_count",
        "manually_rescheduled",
        "owner_user_id",
        "completed_at",
    ):
        assert after[column] == before[column], column
    rows = await follow_ups(owner_conn, world.org, world.cilla)
    assert [r["status"] for r in rows if r["id"] != before["id"]] == (
        ["cancelled"] if creates else []
    )
    # The outreach or reply the action recorded is voided, not deleted.
    async with in_context(owner_conn, org_id=world.org):
        cur = await owner_conn.execute(
            "select count(*) filter (where voided_at is null) as live, count(*) as total"
            " from outreach_events where organization_id = %s and contact_id = %s",
            (world.org, world.cilla),
        )
        counts = await cur.fetchone()
    assert counts["live"] == 1
    assert counts["total"] == (2 if action == "mark-replied" or body.get("channel") else 1)
    # Both the change and the undo are in the history; nothing was removed from it.
    history = await _history(owner_conn, world.org, follow_up["id"])
    assert len(history) >= 2 and {entry[3] for entry in history} == {world.member}


async def test_an_expired_or_foreign_undo_token_is_not_found(
    api: Api,
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    world: World,
) -> None:
    with clock.freeze(MONDAY):
        follow_up = await api.log_outreach(world.cilla)
        done = await api.act(follow_up, "snooze", date="2026-12-01")
    token = done.json()["undo_token"]
    # Another member of the same organization cannot use it, and using it does not burn
    # it for... anyone: a refused token is gone (single use), so the owner's retry is 404.
    await as_user(app_conn, client, world.other_member)
    foreign = await api.post(f"/follow-ups/undo/{token}")
    made_up = await api.post(f"/follow-ups/undo/{'x' * 32}")
    short = await api.post("/follow-ups/undo/kort")
    assert (foreign.status_code, made_up.status_code, short.status_code) == (404, 404, 404)
    row = await _row(owner_conn, world.org, follow_up["id"])
    assert str(row["due_date"]) == "2026-12-01" and row["snooze_count"] == 1

    # An expired token: the key is simply gone.
    from crm.follow_ups.undo import UndoStore

    store: UndoStore = client._transport.app.state.undo_store  # type: ignore[attr-defined]
    await as_user(app_conn, client, world.member)
    with clock.freeze(MONDAY):
        fresh = await api.act(
            await api.get(uuid.UUID(follow_up["id"]), world.cilla), "snooze", preset="next_week"
        )
    await store._client().delete(store._key(fresh.json()["undo_token"]))
    expired = await api.post(f"/follow-ups/undo/{fresh.json()['undo_token']}")
    assert expired.status_code == 404


# --- concurrency --------------------------------------------------------------------------


async def test_the_second_of_two_members_gets_a_conflict(
    api: Api,
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    world: World,
) -> None:
    with clock.freeze(MONDAY):
        follow_up = await api.log_outreach(world.cilla)
        first = await api.act(follow_up, "snooze", preset="tomorrow")
        await as_user(app_conn, client, world.other_member)
        # The other member still has the row as it was.
        second = await api.act(follow_up, "skip", mode="end_sequence")
        note = await client.patch(
            f"{api.base}/follow-ups/{follow_up['id']}",
            json={"note": "x", "expected_updated_at": follow_up["updated_at"]},
        )
    assert first.status_code == 200
    assert second.status_code == 409 and second.json()["error"]["code"] == "stale_write"
    assert note.status_code == 409
    row = await _row(owner_conn, world.org, follow_up["id"])
    assert row["status"] == "open" and row["snooze_count"] == 1 and row["note"] is None


async def test_an_action_on_a_closed_follow_up_is_refused(api: Api, world: World) -> None:
    with clock.freeze(MONDAY):
        follow_up = await api.log_outreach(world.cilla)
        closed = (await api.act(follow_up, "skip", mode="end_sequence")).json()["follow_up"]
        again = await api.act(closed, "snooze", preset="tomorrow")
        cancel = await api.act(closed, "cancel")
    assert again.status_code == 409 and again.json()["error"]["code"] == "follow_up_state"
    assert cancel.status_code == 409


# --- reassign and note --------------------------------------------------------------------


async def test_reassign_to_an_active_member_only(
    api: Api, owner_conn: AppConnection, world: World
) -> None:
    heard: list[events.Reassigned] = []

    async def listen(conn: Any, event: events.Reassigned) -> None:
        heard.append(event)

    events.on_reassigned(listen)
    try:
        outsider = await create_user(owner_conn)
        reader, inactive = await create_user(owner_conn), await create_user(owner_conn)
        await add_member(owner_conn, world.org, reader, role="read_only")
        await add_member(owner_conn, world.org, inactive, status="deactivated")
        with clock.freeze(MONDAY):
            follow_up = await api.log_outreach(world.cilla)
            for user in (outsider, reader, inactive, uuid.uuid4()):
                refused = await api.act(follow_up, "reassign", owner_user_id=str(user))
                assert refused.status_code == 422, refused.text
                assert refused.json()["error"]["reason"] == "not_an_active_member"
            assert (await api.act(follow_up, "reassign")).status_code == 422
            assert heard == []
            response = await api.act(follow_up, "reassign", owner_user_id=str(world.other_member))
    finally:
        events.remove_hook(listen)
    assert response.status_code == 200, response.text
    assert response.json()["follow_up"]["owner_user_id"] == str(world.other_member)
    assert [(e.to_user_id, e.by_user_id) for e in heard] == [(world.other_member, world.member)]


async def test_note_final_review_decisions_and_manual_reminders(
    api: Api, client: httpx.AsyncClient, owner_conn: AppConnection, world: World
) -> None:
    with clock.freeze(MONDAY):
        follow_up = await api.log_outreach(world.cilla)
        noted = await client.patch(
            f"{api.base}/follow-ups/{follow_up['id']}",
            json={"note": " Ring efter lunch ", "expected_updated_at": follow_up["updated_at"]},
        )
        assert noted.status_code == 200 and noted.json()["follow_up"]["note"] == "Ring efter lunch"
        current = noted.json()["follow_up"]
        # Not a final review yet.
        assert (await api.act(current, "close-sequence")).status_code == 409
        for _ in range(3):
            current = (await api.act(current, "skip", mode="next_attempt")).json()["created"]
        assert current["kind"] == "final_review"
        assert (await api.act(current, "complete", channel="phone")).status_code == 409
        more = await api.act(current, "continue-sequence")
        assert more.status_code == 200, more.text
        assert (more.json()["created"]["kind"], more.json()["created"]["due_date"]) == (
            "no_reply",
            "2026-11-30",
        )
        review = (
            await api.act(
                (await api.act(more.json()["created"], "skip", mode="next_attempt")).json()[
                    "created"
                ],
                "close-sequence",
            )
        ).json()["follow_up"]
        assert (review["status"], review["resolution"]) == ("done", "closed_no_reply")

        # A manual reminder on a deal, for another member; then removed.
        created = await api.post(
            "/follow-ups",
            {
                "deal_id": str(world.deal),
                "contact_id": str(world.anna),
                "due_date": "2026-12-15",
                "owner_user_id": str(world.other_member),
                "note": "Hör av dig efter jul",
            },
        )
        assert created.status_code == 201, created.text
        reminder = created.json()["follow_up"]
        assert (reminder["kind"], reminder["attempt_number"]) == ("manual", None)
        assert reminder["owner_user_id"] == str(world.other_member)
        assert reminder["company_id"] == str(world.company)
        for bad in (
            {"due_date": "2026-11-29", "contact_id": str(world.anna)},
            {"due_date": "2026-12-15"},
            {
                "due_date": "2026-12-15",
                "contact_id": str(world.anna),
                "owner_user_id": str(uuid.uuid4()),
            },
        ):
            assert (await api.post("/follow-ups", bad)).status_code == 422, bad
        assert (
            await api.post("/follow-ups", {"due_date": "2026-12-15", "deal_id": str(uuid.uuid4())})
        ).status_code == 404
        # Outreach to the contact leaves a manual reminder alone; skipping one is refused.
        assert (await api.act(reminder, "skip")).status_code == 409
        cancelled = await api.act(reminder, "cancel")
        assert cancelled.json()["follow_up"]["resolution"] == "cancelled_by_user"
        undone = await api.post(f"/follow-ups/undo/{created.json()['undo_token']}")
        # The reminder is already cancelled: undoing its creation changes nothing more.
        assert undone.status_code == 200 and undone.json()["follow_ups"] == []


async def test_a_read_only_member_reads_but_cannot_act(
    api: Api,
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    world: World,
) -> None:
    reader = await create_user(owner_conn)
    await add_member(owner_conn, world.org, reader, role="read_only")
    with clock.freeze(MONDAY):
        follow_up = await api.log_outreach(world.cilla)
        await as_user(app_conn, client, reader)
        listed = await client.get(f"{api.base}/follow-ups", params={"contact_id": str(world.cilla)})
        refused = await api.act(follow_up, "snooze", preset="tomorrow")
    assert listed.status_code == 200 and len(listed.json()["follow_ups"]) == 1
    assert refused.status_code == 403


# --- timeline and audit -------------------------------------------------------------------


async def test_actions_appear_on_the_timeline_and_in_the_audit_log(
    api: Api, client: httpx.AsyncClient, owner_conn: AppConnection, world: World
) -> None:
    await owner_conn.execute(
        "update users set display_name = 'Sara Lind' where id = %s", (world.other_member,)
    )
    with clock.freeze(MONDAY):
        follow_up = await api.log_outreach(world.cilla)
        snoozed = (await api.act(follow_up, "snooze", date="2026-12-11")).json()["follow_up"]
        moved = (await api.act(snoozed, "reassign", owner_user_id=str(world.other_member))).json()[
            "follow_up"
        ]
        skipped = await api.act(moved, "skip", mode="end_sequence", reason="ringde istället")
        await api.post(f"/follow-ups/undo/{skipped.json()['undo_token']}")
    slug = api.base.rsplit("/", 1)[1]
    entries = await timeline(client, slug, "person", world.cilla)
    by_event = {entry["event"]: entry for entry in entries}
    assert by_event["snoozed"]["due_date"] == "2026-12-11" and by_event["snoozed"]["attempt"] == 1
    assert by_event["snoozed"]["actor"] == str(world.member)
    assert by_event["reassigned"]["to_name"] == "Sara Lind"
    assert by_event["reopened"]["actor"] == str(world.member)
    # The undo opened it again, so there is no closed entry any more; the skip and its
    # reason are in the field history.
    assert "closed" not in by_event
    history = await _history(owner_conn, world.org, follow_up["id"])
    assert ("resolution_note", None, "ringde istället", world.member) in history

    async with in_context(owner_conn, org_id=world.org):
        cur = await owner_conn.execute(
            "select action, actor_user_id, target_id, metadata from audit_log"
            " where action like 'follow\\_up.%' order by occurred_at, id"
        )
        audits = await cur.fetchall()
    assert [a["action"] for a in audits] == [
        "follow_up.snoozed",
        "follow_up.reassigned",
        "follow_up.skipped",
        "follow_up.undone",
    ]
    assert {a["actor_user_id"] for a in audits} == {world.member}
    # Ids and option values only: never the reason.
    assert "ringde" not in str([a["metadata"] for a in audits])
    assert audits[0]["metadata"]["due_date"] == "2026-12-11"


# --- isolation ----------------------------------------------------------------------------


async def test_another_organizations_follow_ups_and_members_do_not_exist(
    api: Api, owner_conn: AppConnection, world: World
) -> None:
    other = await build_world(owner_conn, "Annan Organisation AB")
    async with in_context(owner_conn, org_id=other.org):
        cur = await owner_conn.execute(
            "insert into follow_ups (organization_id, contact_id, owner_user_id, kind,"
            " attempt_number, due_date, original_due_date)"
            " values (%s, %s, %s, 'no_reply', 1, '2026-12-04', '2026-12-04') returning *",
            (other.org, other.cilla, other.member),
        )
        foreign = await cur.fetchone()
    assert foreign is not None
    with clock.freeze(MONDAY):
        fake = {"id": str(foreign["id"]), "updated_at": foreign["updated_at"].isoformat()}
        for action, body in (
            ("snooze", {"preset": "tomorrow"}),
            ("skip", {"mode": "end_sequence"}),
            ("complete", {"channel": "phone"}),
            ("mark-replied", {}),
            ("reassign", {"owner_user_id": str(world.member)}),
            ("close-sequence", {}),
            ("continue-sequence", {}),
            ("cancel", {}),
        ):
            response = await api.act(fake, action, **body)
            assert response.status_code == 404, (action, response.text)
        # Own follow-up, another organization's member as the new owner.
        own = await api.log_outreach(world.cilla)
        refused = await api.act(own, "reassign", owner_user_id=str(other.member))
        reminder = await api.post(
            "/follow-ups", {"contact_id": str(other.cilla), "due_date": "2026-12-15"}
        )
        listed = await api.client.get(
            f"{api.base}/follow-ups", params={"contact_id": str(other.cilla)}
        )
    assert refused.status_code == 422 and reminder.status_code == 404
    assert listed.json() == {"follow_ups": []}
    unchanged = await _row(owner_conn, other.org, foreign["id"])
    assert unchanged["updated_at"] == foreign["updated_at"] and unchanged["status"] == "open"
    assert (await _row(owner_conn, world.org, own["id"]))["owner_user_id"] == world.member
