"""A contact's newsletter status in lists, filters, saved views and on deal cards (#139).

Suppressions are keyed hashes and many have no consent row, so these tests cover the
cases a pure SQL join would miss: an opt-out of someone who never subscribed, an admin
block of a contact's second address. Fictional data only (R2)."""

import json
import uuid
from typing import Any

import httpx
import pytest
from psycopg import sql

from crm.entities.registry import REGISTRY, DeferredSQL
from crm.gdpr.email_hash import email_hash
from crm.newsletter import consent
from crm.newsletter.status import summaries

from .conftest import Side, World, address
from .test_eligibility import existing_customer, subscribe

pytestmark = pytest.mark.integration

SUPPRESSED = {"unsubscribed", "bounced", "complaint", "blocked"}


async def _suppress(world: World, side: Side, email: str, reason: str) -> None:
    await world.run(
        side,
        lambda conn: consent.suppress(
            conn,
            world.settings,
            side.id,
            email,
            reason=reason,
            source="crm_admin",
            actor_user_id=side.admin,
        ),
        side.admin,
    )


async def _every_state(world: World, side: Side) -> dict[str, uuid.UUID]:
    """One contact per chip state; the first name is the state."""
    people: dict[str, uuid.UUID] = {}

    async def person(state: str, email: str, **extra: Any) -> uuid.UUID:
        people[state] = await world.person(side, email, first_name=state, **extra)
        return people[state]

    email = address("prenumerant")
    await subscribe(world, side, await person("subscribed", email), email)

    email = address("vantar")
    pending = await person("pending", email)
    await world.run(
        side,
        lambda conn: consent.record_signup(
            conn,
            world.settings,
            side.id,
            email=email,
            person_id=pending,
            consent_text="Ja tack.",
            consent_text_version="2026-11",
            source="website_form",
        ),
    )

    await existing_customer(
        world,
        side,
        await person("existing_customer", address("kund"), company=side.customer),
    )
    await person("none", address("ingen"))

    # Never subscribed, then "Avregistrera" on the record page: no consent row at all.
    never = await person("unsubscribed", address("aldrig"))
    await world.run(
        side,
        lambda conn: consent.opt_out_person(
            conn, world.settings, side.id, never, actor_user_id=side.member, note=None
        ),
        side.member,
    )

    email = address("studsar")
    await _suppress(world, side, email, "hard_bounce")
    await person("bounced", email)

    email = address("klagar")
    await _suppress(world, side, email, "complaint")
    await person("complaint", email)

    # An admin block of the contact's second address (not the primary one).
    blocked = await person("blocked", address("forsta"))
    second = address("andra")
    async with world.tx(side, side.member) as conn:
        await conn.execute(
            "insert into person_emails (organization_id, person_id, email, is_primary)"
            " values (%s, %s, %s, false)",
            (side.id, blocked, second),
        )
    await _suppress(world, side, second.upper(), "admin_block")
    return people


def _url(side: Side, entity: str = "person") -> str:
    return f"/api/o/{side.slug}/records/{entity}"


async def _list(
    client: httpx.AsyncClient, side: Side, filters: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    response = await client.get(_url(side), params={"filters": json.dumps(filters), "limit": 200})
    assert response.status_code == 200, response.text
    rows: list[dict[str, Any]] = response.json()["rows"]
    return rows


async def test_every_state_and_the_filter_agree(world: World, client: httpx.AsyncClient) -> None:
    people = await _every_state(world, world.a)
    # Organization B suppresses A's subscriber's address and subscribes A's opted-out one:
    # neither reaches organization A.
    await _every_state(world, world.b)

    found = await world.run(
        world.a, lambda conn: summaries(conn, world.settings, world.a.id, people.values())
    )
    assert {state: found[pid].state for state, pid in people.items()} == {
        state: state for state in people
    }
    assert found[people["subscribed"]].since is not None
    assert found[people["existing_customer"]].since is not None
    assert found[people["none"]].since is None

    await world.sign_in(client, world.a.member)
    rows = await _list(client, world.a, [])
    by_name = {row["first_name"]: row for row in rows if row["first_name"] in people}
    assert len(by_name) == len(people)
    for state, row in by_name.items():
        assert row["newsletter"]["state"] == state
        expected = "suppressed" if state in SUPPRESSED else state
        assert row["newsletter_status"] == expected

    for status in ("subscribed", "existing_customer", "pending", "suppressed", "none"):
        filtered = await _list(
            client, world.a, [{"field": "newsletter_status", "op": "any_of", "value": [status]}]
        )
        names = {row["first_name"] for row in filtered if row["first_name"] in people}
        assert names == {n for n, r in by_name.items() if r["newsletter_status"] == status}, status
        # Every row the filter keeps presents the same status (A's other contacts too).
        assert {row["newsletter_status"] for row in filtered} == {status}

    # It combines with other filters (AND) and with "is none of".
    combined = await _list(
        client,
        world.a,
        [
            {"field": "newsletter_status", "op": "none_of", "value": ["suppressed", "none"]},
            {"field": "full_name", "op": "contains", "value": "pend"},
        ],
    )
    assert [row["first_name"] for row in combined] == ["pending"]

    # Every contact has a status ("none" included): "är tom" would match no one and
    # "är inte tom" everyone, so the field offers neither and the API refuses them.
    for op in ("empty", "not_empty"):
        refused = await client.get(
            _url(world.a),
            params={"filters": json.dumps([{"field": "newsletter_status", "op": op}])},
        )
        assert refused.status_code == 400, (op, refused.text)
        assert refused.json()["error"]["code"] == "invalid_filter"
    meta = await client.get(f"/api/o/{world.a.slug}/meta/person")
    assert meta.status_code == 200, meta.text
    fields = {f["name"]: f for f in meta.json()["fields"]}
    assert fields["newsletter_status"]["always_set"] is True
    assert fields["full_name"]["always_set"] is False


async def test_the_filter_works_in_saved_views_and_bulk_selection(
    world: World, client: httpx.AsyncClient
) -> None:
    people = await _every_state(world, world.a)
    await world.sign_in(client, world.a.member)
    view_filter = {"field": "newsletter_status", "op": "any_of", "value": ["suppressed"]}
    created = await client.post(
        f"/api/o/{world.a.slug}/views",
        json={
            "object_type": "person",
            "name": "Spärrade",
            "visibility": "private",
            "config": {"filters": [view_filter]},
        },
    )
    assert created.status_code == 201, created.text

    # "Markera alla som matchar" (#44) resolves the same filter.
    bulk = await client.post(
        f"/api/o/{world.a.slug}/records/person/bulk",
        json={
            "selection": {"filter_snapshot": {"filters": [view_filter]}},
            "action": "set_owner",
            "params": {"user_id": str(world.a.member)},
        },
    )
    assert bulk.status_code == 200, bulk.text
    assert bulk.json()["matched"] == len(SUPPRESSED)
    assert set(people) >= SUPPRESSED


async def test_the_deal_card_flags_a_suppressed_primary_contact(
    world: World, client: httpx.AsyncClient
) -> None:
    people = await _every_state(world, world.a)
    async with world.tx(world.a, world.a.admin) as conn:
        for state in ("bounced", "subscribed"):
            await conn.execute(
                "insert into deals (organization_id, name, pipeline_id, stage_id, currency,"
                " position, primary_contact_id) values (%s, %s, %s, %s, 'SEK', 'a', %s)",
                (world.a.id, f"Affär {state}", world.a.pipeline, world.a.won_stage, people[state]),
            )
    await world.sign_in(client, world.a.member)
    response = await client.get(_url(world.a, "deal"), params={"limit": 200})
    assert response.status_code == 200, response.text
    flags = {
        row["name"]: row["primary_contact"]["newsletter_suppressed"]
        for row in response.json()["rows"]
        if row["primary_contact"]
    }
    assert flags == {"Affär bounced": True, "Affär subscribed": False}


async def test_the_record_page_summary_matches_the_list(
    world: World, client: httpx.AsyncClient
) -> None:
    people = await _every_state(world, world.a)
    await world.sign_in(client, world.a.member)
    for state in ("unsubscribed", "blocked", "existing_customer"):
        response = await client.get(f"/api/o/{world.a.slug}/people/{people[state]}/newsletter")
        assert response.status_code == 200, response.text
        assert response.json()["summary"]["state"] == state


async def test_an_unprepared_deferred_field_never_runs(world: World) -> None:
    spec = REGISTRY.get("person").fields["newsletter_status"]
    assert isinstance(spec.sql_expr, DeferredSQL)
    async with world.tx(world.a) as conn:
        with pytest.raises(RuntimeError, match="not prepared"):
            await conn.execute(sql.SQL("select {} from people t limit 1").format(spec.sql_expr))


async def test_the_timeline_names_the_newsletter_sync(
    world: World, client: httpx.AsyncClient
) -> None:
    email = address("synk")
    person = await world.person(world.a, email)
    await subscribe(world, world.a, person, email)
    await world.run(
        world.a,
        lambda conn: consent.withdraw(
            conn,
            world.a.id,
            email_hash(world.settings, world.a.id, email),
            source="esp_bounce",
            actor_user_id=None,
        ),
    )
    await world.sign_in(client, world.a.member)
    response = await client.get(f"/api/o/{world.a.slug}/timeline/person/{person}")
    assert response.status_code == 200, response.text
    suppressed = [
        item
        for item in response.json()["items"]
        if item.get("payload", {}).get("child_entity_type") == "marketing_suppression"
    ]
    assert [item["source"] for item in suppressed] == ["newsletter_sync"]
