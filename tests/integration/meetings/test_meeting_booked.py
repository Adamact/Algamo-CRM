# ruff: noqa: F811 - the fixtures are imported from the calendar sync tests
"""Möte bokat (#128) end to end with Graph mocked: calendar sync suggests or makes the move
to "Möte bokat", members accept or dismiss, a cancelled meeting expires its suggestions,
and the contact's follow-ups close. All names and addresses are fictional."""

import uuid
from typing import Any

import pytest

from crm.kunder import deals as deal_service
from crm.kunder.pipeline_templates import seed_pipeline
from crm.mail.rematch import rematch_contact
from crm.meetings.graph import Attendee
from crm.tenant.tx import system_tx
from integration.kunder.test_quote_workflow import audit, person
from integration.meetings.test_calendar_sync import (  # noqa: F401 - fixtures
    BERTIL,
    CECILIA,
    Setup,
    _company_with,
    _keys,
    calendar_app,
    meeting,
    page,
    setup,
)
from integration.tenancy import in_context, sign_in
from integration.test_members import Org

pytestmark = pytest.mark.integration


async def _stages(s: Setup, org: Org | None = None) -> dict[str, uuid.UUID]:
    org = org or s.org
    async with in_context(s.owner, org_id=org.id):
        await seed_pipeline(s.owner, org.id, "sales_b2b")  # type: ignore[arg-type]
        cur = await s.owner.execute(
            "select key, id from pipeline_stages where organization_id = %s and deleted_at is null",
            (org.id,),
        )
        return {row["key"]: row["id"] for row in await cur.fetchall()}


async def _deal(
    s: Setup,
    stage: uuid.UUID,
    *,
    contact: str | None = None,
    company: str | None = None,
    name: str = "Attestro Kontroll",
    org: Org | None = None,
    deleted: bool = False,
) -> str:
    org = org or s.org
    async with in_context(s.owner, org_id=org.id):
        cur = await s.owner.execute(
            "select pipeline_id, category from pipeline_stages where id = %s", (stage,)
        )
        found = await cur.fetchone()
        assert found is not None
        closed = found["category"] != "open"
        cur = await s.owner.execute(
            "insert into deals (organization_id, name, pipeline_id, stage_id, currency,"
            " position, primary_contact_id, company_id, closed_at, deleted_at)"
            " values (%s, %s, %s, %s, 'SEK', %s, %s, %s,"
            " case when %s then now() end, case when %s then now() end) returning id",
            (
                org.id,
                name,
                found["pipeline_id"],
                stage,
                f"a{uuid.uuid4().hex[:6]}",
                contact,
                company,
                closed,
                deleted,
            ),
        )
        row = await cur.fetchone()
    assert row is not None
    return str(row["id"])


async def _mode(s: Setup, mode: str, org: Org | None = None) -> None:
    org = org or s.org
    async with in_context(s.owner, org_id=org.id):
        await s.owner.execute(
            "update organizations set settings = jsonb_set(settings, '{meeting_booked}',"
            " jsonb_build_object('mode', %s::text), true) where id = %s",
            (mode, org.id),
        )


async def _suggestions(s: Setup, org: Org | None = None) -> list[dict[str, Any]]:
    org = org or s.org
    return await s.rows(
        "select deal_id::text as deal, status, reason, meeting_cancelled_at,"
        " decided_by_user_id from stage_suggestions where organization_id = %s"
        " order by created_at, id",
        (org.id,),
    )


async def _stage_of(s: Setup, deal: str, org: Org | None = None) -> uuid.UUID:
    async with in_context(s.owner, org_id=(org or s.org).id):
        cur = await s.owner.execute("select stage_id from deals where id = %s", (deal,))
        row = await cur.fetchone()
    assert row is not None
    found: uuid.UUID = row["stage_id"]
    return found


async def _follow_up(s: Setup, contact: str) -> str:
    async with in_context(s.owner, org_id=s.org.id):
        cur = await s.owner.execute(
            "insert into follow_ups (organization_id, contact_id, owner_user_id, kind,"
            " attempt_number, due_date, original_due_date)"
            " values (%s, %s, %s, 'no_reply', 1, current_date + 3, current_date + 3)"
            " returning id",
            (s.org.id, contact, s.org.member),
        )
        row = await cur.fetchone()
    assert row is not None
    return str(row["id"])


async def test_suggest_creates_one_suggestion_per_candidate_once(setup: Setup) -> None:
    s = setup
    stages = await _stages(s)
    bertil = await person(s.owner, s.org, "Bertil", BERTIL)
    company = await _company_with(s, bertil)
    own = await _deal(s, stages["contacted"], contact=bertil, name="Bertils affär")
    companys = await _deal(s, stages["new_lead"], company=company, name="Bolagets affär")
    # Never touched: at or past the stage, won, in the Papperskorg.
    at = await _deal(s, stages["meeting_booked"], contact=bertil)
    past = await _deal(s, stages["quote_sent"], contact=bertil)
    won = await _deal(s, stages["won"], contact=bertil)
    gone = await _deal(s, stages["new_lead"], contact=bertil, deleted=True)
    follow_up = await _follow_up(s, bertil)

    assert await s.sync(page(meeting("m-1", BERTIL))) == "synced"
    found = await _suggestions(s)
    assert sorted(r["deal"] for r in found) == sorted([own, companys])
    assert {r["status"] for r in found} == {"pending"}
    for untouched, stage in (
        (at, "meeting_booked"),
        (past, "quote_sent"),
        (won, "won"),
        (gone, "new_lead"),
        (own, "contacted"),
    ):
        assert await _stage_of(s, untouched) == stages[stage]

    # The contact's follow-up is closed: a meeting is booked (R8).
    [closed] = await s.rows("select status, resolution from follow_ups where id = %s", (follow_up,))
    assert closed == {"status": "cancelled", "resolution": "meeting_booked"}

    # Again, and a second member with the same meeting: nothing new.
    assert await s.sync(page(meeting("m-1", BERTIL, subject="Ny rubrik"))) == "synced"
    second = await s.mailbox_for(s.org.admin)
    assert (
        await s.sync(
            page(meeting("kopia", BERTIL, ical_uid="ical-m-1")), user=s.org.admin, mailbox=second
        )
        == "synced"
    )
    assert len(await _suggestions(s)) == 2

    answer = await s.client.get(s.url("stage-suggestions"))
    assert answer.status_code == 200, answer.text
    listed = answer.json()["suggestions"]
    assert {item["deal"]["id"] for item in listed} == {own, companys}
    assert {item["kind"] for item in listed} == {"suggestion"}
    assert {item["contact"]["name"] for item in listed} == {"Bertil Öberg"}
    assert {item["stage"]["name"] for item in listed} == {"Möte bokat"}
    only = await s.client.get(s.url(f"stage-suggestions?deal_id={own}"))
    assert [i["deal"]["id"] for i in only.json()["suggestions"]] == [own]


async def test_a_declined_past_or_later_occurrence_does_not_qualify(setup: Setup) -> None:
    s = setup
    stages = await _stages(s)
    bertil = await person(s.owner, s.org, "Bertil", BERTIL)
    cecilia = await person(s.owner, s.org, "Cecilia", CECILIA)
    await _deal(s, stages["contacted"], contact=bertil)
    cecilias = await _deal(s, stages["contacted"], contact=cecilia)
    declined = meeting("m-nej", attendees=(Attendee(BERTIL, None, "declined"),))
    assert await s.sync(page(declined, meeting("m-forr", BERTIL, days=-3))) == "synced"
    assert await _suggestions(s) == []

    # A series: only its first occurrence is a booked meeting.
    series = [
        meeting(f"v-{i}", CECILIA, days=2 + 7 * i, series_master_id="serie", ical_uid=f"s-{i}")
        for i in range(2)
    ]
    assert await s.sync(page(*series)) == "synced"
    found = await _suggestions(s)
    assert [r["deal"] for r in found] == [cecilias]
    assert await s.rows(
        "select source_key from stage_suggestions where organization_id = %s", (s.org.id,)
    ) == [{"source_key": "s-0"}]


async def test_auto_moves_one_candidate_and_suggests_for_two(setup: Setup) -> None:
    s = setup
    stages = await _stages(s)
    await _mode(s, "auto")
    bertil = await person(s.owner, s.org, "Bertil", BERTIL)
    deal = await _deal(s, stages["contacted"], contact=bertil)

    assert await s.sync(page(meeting("m-auto", BERTIL))) == "synced"
    assert await _stage_of(s, deal) == stages["meeting_booked"]
    [row] = await _suggestions(s)
    assert (row["status"], row["reason"], row["decided_by_user_id"]) == ("accepted", "auto", None)
    [event] = await s.rows(
        "select actor_type, actor_user_id, source, source_ref, old_value, new_value"
        " from record_events where entity_id = %s and field = 'stage_id'",
        (deal,),
    )
    # "Kalendersynk", on behalf of the member whose calendar it was.
    assert (event["actor_type"], event["actor_user_id"], event["source"]) == (
        "system",
        s.org.member,
        "calendar_sync",
    )
    assert event["source_ref"].startswith("stage_suggestion:")
    assert str(event["new_value"]) == str(stages["meeting_booked"])
    [logged] = await audit(s.owner, s.org, "stage_suggestion.auto_moved")
    assert logged["actor_type"] == "system" and str(logged["target_id"]) == deal

    timeline = await s.client.get(s.url(f"timeline/deal/{deal}"))
    keys = [i["payload"].get("message_key") for i in timeline.json()["items"]]
    assert "meetings.child.autoMoved" in keys

    # The meeting is cancelled: the deal stays, a notice asks a member to decide.
    cancelled = meeting("m-auto", BERTIL, is_cancelled=True)
    assert await s.sync(page(cancelled)) == "synced"
    assert await _stage_of(s, deal) == stages["meeting_booked"]
    [row] = await _suggestions(s)
    assert row["status"] == "accepted" and row["meeting_cancelled_at"] is not None
    listed = (await s.client.get(s.url("stage-suggestions"))).json()["suggestions"]
    assert [(i["kind"], i["deal"]["id"]) for i in listed] == [("cancelled", deal)]
    timeline = await s.client.get(s.url(f"timeline/deal/{deal}"))
    keys = [i["payload"].get("message_key") for i in timeline.json()["items"]]
    assert "meetings.child.meetingCancelled" in keys
    answer = await s.client.post(s.url(f"stage-suggestions/{listed[0]['id']}/dismiss"))
    assert answer.status_code == 200, answer.text
    assert (await s.client.get(s.url("stage-suggestions"))).json()["suggestions"] == []

    # Two candidates: suggestions instead of a guess.
    cecilia = await person(s.owner, s.org, "Cecilia", CECILIA)
    first = await _deal(s, stages["new_lead"], contact=cecilia)
    second = await _deal(s, stages["contacted"], contact=cecilia)
    assert await s.sync(page(meeting("m-tva", CECILIA))) == "synced"
    pending = [r for r in await _suggestions(s) if r["status"] == "pending"]
    assert sorted(r["deal"] for r in pending) == sorted([first, second])
    assert await _stage_of(s, first) == stages["new_lead"]


async def test_off_makes_no_suggestions_or_moves(setup: Setup) -> None:
    s = setup
    stages = await _stages(s)
    await _mode(s, "off")
    bertil = await person(s.owner, s.org, "Bertil", BERTIL)
    deal = await _deal(s, stages["contacted"], contact=bertil)
    assert await s.sync(page(meeting("m-av", BERTIL))) == "synced"
    assert await _suggestions(s) == []
    assert await _stage_of(s, deal) == stages["contacted"]


async def test_accept_dismiss_and_cancellation(setup: Setup) -> None:
    s = setup
    stages = await _stages(s)
    bertil = await person(s.owner, s.org, "Bertil", BERTIL)
    cecilia = await person(s.owner, s.org, "Cecilia", CECILIA)
    accepted = await _deal(s, stages["contacted"], contact=bertil)
    moved = await _deal(s, stages["new_lead"], contact=cecilia, name="Flyttad")
    dismissed = await _deal(s, stages["new_lead"], contact=cecilia, name="Ignorerad")
    assert await s.sync(page(meeting("m-a", BERTIL), meeting("m-c", CECILIA))) == "synced"
    by_deal = {
        i["deal"]["id"]: i
        for i in (await s.client.get(s.url("stage-suggestions"))).json()["suggestions"]
    }
    assert set(by_deal) == {accepted, moved, dismissed}

    # "Flytta": the member moves the deal; history names the suggestion.
    answer = await s.client.post(s.url(f"stage-suggestions/{by_deal[accepted]['id']}/accept"))
    assert answer.status_code == 200, answer.text
    assert answer.json()["status"] == "accepted"
    assert await _stage_of(s, accepted) == stages["meeting_booked"]
    [event] = await s.rows(
        "select actor_type, actor_user_id, source, source_ref from record_events"
        " where entity_id = %s and field = 'stage_id'",
        (accepted,),
    )
    assert (event["actor_type"], event["actor_user_id"]) == ("user", s.org.member)
    assert event["source_ref"] == f"stage_suggestion:{by_deal[accepted]['id']}"
    [logged] = await audit(s.owner, s.org, "stage_suggestion.accepted")
    assert logged["actor_user_id"] == s.org.member
    again = await s.client.post(s.url(f"stage-suggestions/{by_deal[accepted]['id']}/accept"))
    assert again.status_code == 409

    # Moved by someone else meanwhile: "Affären har redan flyttats".
    async with in_context(s.owner, org_id=s.org.id):
        await s.owner.execute(
            "update deals set stage_id = %s where id = %s", (stages["quote_sent"], moved)
        )
    answer = await s.client.post(s.url(f"stage-suggestions/{by_deal[moved]['id']}/accept"))
    assert answer.status_code == 200, answer.text
    assert (answer.json()["status"], answer.json()["reason"]) == ("expired", "already_moved")
    assert await _stage_of(s, moved) == stages["quote_sent"]

    # "Ignorera".
    answer = await s.client.post(s.url(f"stage-suggestions/{by_deal[dismissed]['id']}/dismiss"))
    assert answer.status_code == 200, answer.text
    assert answer.json()["status"] == "dismissed"
    [logged] = await audit(s.owner, s.org, "stage_suggestion.dismissed")
    assert str(logged["target_id"]) == dismissed
    history = await s.rows(
        "select field from record_events where entity_type = 'stage_suggestion'"
        " and entity_id = %s and action = 'updated'",
        (by_deal[dismissed]["id"],),
    )
    assert "status" in {h["field"] for h in history}
    timeline = await s.client.get(s.url(f"timeline/deal/{dismissed}"))
    keys = [i["payload"].get("message_key") for i in timeline.json()["items"]]
    assert "meetings.child.suggestionDismissed" in keys

    # A new meeting removed before anyone decided: its suggestion expires.
    cecilias = await _deal(s, stages["new_lead"], contact=cecilia, name="Senare")
    assert await s.sync(page(meeting("m-sen", CECILIA))) == "synced"
    assert await s.sync(page(removed=("m-sen",))) == "synced"
    [late] = [r for r in await _suggestions(s) if r["deal"] == cecilias]
    assert (late["status"], late["reason"]) == ("expired", "meeting_cancelled")

    # Readers cannot decide.
    await sign_in(s.app_conn, s.client, s.org.reader)
    answer = await s.client.post(s.url(f"stage-suggestions/{by_deal[accepted]['id']}/dismiss"))
    assert answer.status_code == 403


async def test_organizations_are_isolated(setup: Setup) -> None:
    s = setup
    stages = await _stages(s)
    theirs = await _stages(s, s.other)
    # The other organization knows the same address; the meeting is only in ours.
    their_bertil = await person(s.owner, s.other, "Bertil", BERTIL)
    their_deal = await _deal(s, theirs["contacted"], contact=their_bertil, org=s.other)
    bertil = await person(s.owner, s.org, "Bertil", BERTIL)
    await _deal(s, stages["contacted"], contact=bertil)
    assert await s.sync(page(meeting("m-iso", BERTIL))) == "synced"
    assert await _suggestions(s, s.other) == []
    assert await _stage_of(s, their_deal, s.other) == theirs["contacted"]

    async with in_context(s.owner, org_id=s.other.id):
        cur = await s.owner.execute(
            "insert into stage_suggestions (organization_id, deal_id, suggested_stage_id,"
            " source_type, source_key, meeting_starts_at)"
            " values (%s, %s, %s, 'calendar_event', 'theirs', now()) returning id",
            (s.other.id, their_deal, theirs["meeting_booked"]),
        )
        row = await cur.fetchone()
    assert row is not None
    for action in ("accept", "dismiss"):
        answer = await s.client.post(s.url(f"stage-suggestions/{row['id']}/{action}"))
        assert answer.status_code == 404
    listed = (await s.client.get(s.url("stage-suggestions?status=pending"))).json()
    assert str(row["id"]) not in {i["id"] for i in listed["suggestions"]}


async def test_settings_validate_the_stage(setup: Setup) -> None:
    s = setup
    stages = await _stages(s)
    await sign_in(s.app_conn, s.client, s.org.admin)
    path = s.url("settings/sections/meeting_booked")
    answer = await s.client.get(path)
    assert answer.status_code == 200, answer.text
    assert answer.json()["mode"] == "suggest"
    answer = await s.client.patch(path, json={"stage_id": str(stages["won"])})
    assert answer.status_code == 422
    answer = await s.client.patch(path, json={"mode": "auto", "stage_id": str(stages["demo_done"])})
    assert answer.status_code == 200, answer.text
    assert answer.json()["mode"] == "auto"
    assert await audit(s.owner, s.org, "org.settings_updated")


async def test_a_contact_found_later_counts_as_booked(setup: Setup) -> None:
    """The meeting was synced before anyone knew the address; the contact's address is
    added later, and the rematch job links the meeting (#127) and suggests the move."""
    s = setup
    stages = await _stages(s)
    assert await s.sync(page(meeting("m-okand", CECILIA))) == "synced"
    assert await _suggestions(s) == []
    cecilia = await person(s.owner, s.org, "Cecilia", CECILIA)
    deal = await _deal(s, stages["contacted"], contact=cecilia)
    follow_up = await _follow_up(s, cecilia)
    async with system_tx(s.db, s.org.id, "email-sync") as conn:
        await rematch_contact(conn, s.org.id, uuid.UUID(cecilia))
    [row] = await _suggestions(s)
    assert (row["deal"], row["status"]) == (deal, "pending")
    [closed] = await s.rows("select resolution from follow_ups where id = %s", (follow_up,))
    assert closed["resolution"] == "meeting_booked"


async def test_a_failing_move_never_stops_the_calendar(setup: Setup) -> None:
    s = setup
    stages = await _stages(s)
    await _mode(s, "auto")
    bertil = await person(s.owner, s.org, "Bertil", BERTIL)
    deal = await _deal(s, stages["contacted"], contact=bertil)

    async def broken(*_args: Any) -> None:
        raise RuntimeError("a stage hook failed")

    deal_service.on_deal_stage_changed(broken)
    try:
        assert await s.sync(page(meeting("m-fel", BERTIL))) == "synced"
    finally:
        deal_service.remove_deal_stage_hook(broken)
    assert await _stage_of(s, deal) == stages["contacted"]
    assert await _suggestions(s) == []
    stored = await s.rows(
        "select external_id from calendar_events where organization_id = %s", (s.org.id,)
    )
    assert stored == [{"external_id": "m-fel"}]
