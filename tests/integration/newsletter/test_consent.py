"""Newsletter consent records and the marketing suppression list (#138), against a real
Postgres: signup, confirmation and the lifting of suppressions, withdrawal, the existing
customer basis, the API with its permissions and audit rows, the contact's timeline, the
GDPR erasure hook, the append-only suppression list and the IP purge."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from psycopg import errors

from crm.core import clock
from crm.core.errors import ApiError
from crm.gdpr import erasure, journal
from crm.gdpr.email_hash import email_hash
from crm.newsletter import consent
from crm.newsletter.eligibility import batch_draft_skip_reason, is_suppressed
from crm.newsletter.ip_purge import purge_all
from crm.worker.jobs.consent_ip_purge import consent_ip_purge
from integration.isolation.fixtures import OrgSide
from integration.isolation.jobs import assert_job_isolated
from integration.tenancy import in_context

from .conftest import Side, World, address
from .test_eligibility import TEXT, existing_customer, subscribe

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 8, 3, 45, tzinfo=UTC)


def months_ago(months: int) -> datetime:
    return NOW - timedelta(days=months * 30.5)


def url(side: Side, path: str) -> str:
    return f"/api/o/{side.slug}{path}"


async def suppressions(world: World, side: Side, email: str) -> list[dict[str, Any]]:
    return await world.rows(
        side,
        "select * from marketing_suppressions where organization_id = %s and email_hash = %s"
        " order by created_at, id",
        (side.id, email_hash(world.settings, side.id, email)),
    )


async def consents(world: World, side: Side, person: uuid.UUID) -> list[dict[str, Any]]:
    return await world.rows(
        side,
        "select * from marketing_consents where organization_id = %s and person_id = %s"
        " order by created_at, id",
        (side.id, person),
    )


async def audit_actions(world: World, side: Side) -> list[dict[str, Any]]:
    return await world.rows(
        side,
        "select action, route, http_method, metadata, actor_user_id from audit_log"
        " where organization_id = %s order by occurred_at, id",
        (side.id,),
    )


# --- signup, confirmation, withdrawal ----------------------------------------------------


async def test_a_signup_is_pending_and_keeps_its_proof(world: World) -> None:
    email = address("anmalan")
    person = await world.person(world.a, email)

    row = await world.run(
        world.a,
        lambda conn: consent.record_signup(
            conn,
            world.settings,
            world.a.id,
            email=f" {email.upper()} ",
            person_id=person,
            consent_text=TEXT,
            consent_text_version="2026-11",
            source="website_form",
            source_detail="https://exempel.test/nyhetsbrev",
            ip_address="192.0.2.44",
            user_agent="Testläsare/1.0",
        ),
    )

    assert row["status"] == "pending" and row["basis"] == "double_opt_in"
    assert row["email"] == email and row["consent_text"] == TEXT
    assert row["consent_text_version"] == "2026-11" and row["requested_at"] is not None
    assert str(row["ip_address"]) == "192.0.2.44" and row["user_agent"] == "Testläsare/1.0"
    assert row["email_hash"] == email_hash(world.settings, world.a.id, email)


async def test_confirming_lifts_every_open_suppression_and_keeps_the_rows(world: World) -> None:
    email = address("tillbaka")
    person = await world.person(world.a, email)
    for reason in ("admin_block", "unsubscribed"):
        await world.run(
            world.a,
            lambda conn, reason=reason: consent.suppress(
                conn,
                world.settings,
                world.a.id,
                email,
                reason=reason,
                source="test",
                actor_user_id=None,
            ),
        )
    assert await world.audience(world.a) == set()

    confirmed = await subscribe(world, world.a, person, email)

    rows = await suppressions(world, world.a, email)
    assert len(rows) == 2
    assert all(r["lifted_at"] == confirmed["confirmed_at"] for r in rows)
    assert all(r["lifted_by_consent_id"] == confirmed["id"] for r in rows)
    assert await world.audience(world.a) == {person}
    assert (
        await world.run(
            world.a, lambda conn: is_suppressed(conn, world.settings, world.a.id, email)
        )
        is None
    )


async def test_withdraw_adds_exactly_one_suppression_and_takes_effect_at_once(
    world: World,
) -> None:
    email = address("avregistrera")
    person = await world.person(world.a, email)
    subscribed = await subscribe(world, world.a, person, email)
    assert await world.audience(world.a) == {person}

    result = await world.run(
        world.a,
        lambda conn: consent.withdraw(
            conn,
            world.a.id,
            subscribed["email_hash"],
            source="esp_unsubscribe",
            actor_user_id=None,
            note=None,
        ),
    )

    [row] = await suppressions(world, world.a, email)
    assert row["reason"] == "unsubscribed" and row["lifted_at"] is None
    assert result["suppression"]["id"] == row["id"]
    [ended] = await consents(world, world.a, person)
    assert ended["status"] == "withdrawn" and ended["withdrawal_source"] == "esp_unsubscribe"
    assert ended["withdrawn_at"] is not None
    assert await world.audience(world.a) == set()
    reason = await world.run(
        world.a, lambda conn: batch_draft_skip_reason(conn, world.settings, world.a.id, person)
    )
    assert reason == "suppressed"


async def test_the_suppression_list_holds_no_address(world: World) -> None:
    email = address("hemlig")
    await world.run(
        world.a,
        lambda conn: consent.suppress(
            conn,
            world.settings,
            world.a.id,
            email,
            reason="manual_opt_out",
            source="telefon",
            actor_user_id=world.a.member,
            note="Ringde och sa nej",
        ),
        world.a.member,
    )

    [row] = await world.rows(
        world.a,
        "select to_jsonb(s)::text as raw, s.email_hash from marketing_suppressions s"
        " where organization_id = %s",
        (world.a.id,),
    )
    columns = await world.rows(
        world.a,
        "select column_name from information_schema.columns"
        " where table_schema = 'public' and table_name = 'marketing_suppressions'",
        (),
    )
    local = email.split("@")[0]
    assert email not in row["raw"] and local not in row["raw"] and "exempel" not in row["raw"]
    assert len(row["email_hash"]) == 64
    assert not {"email", "person_id", "contact_id"} & {c["column_name"] for c in columns}


async def test_the_app_role_cannot_delete_or_rewrite_a_suppression(world: World) -> None:
    await world.run(
        world.a,
        lambda conn: consent.suppress(
            conn,
            world.settings,
            world.a.id,
            address("kvar"),
            reason="complaint",
            source="esp_complaint",
            actor_user_id=None,
        ),
    )

    with pytest.raises(errors.InsufficientPrivilege):
        async with world.tx(world.a, world.a.admin) as conn:
            await conn.execute("delete from marketing_suppressions")
    with pytest.raises(errors.InsufficientPrivilege):
        async with world.tx(world.a, world.a.admin) as conn:
            await conn.execute("update marketing_suppressions set reason = 'admin_block'")
    with pytest.raises(errors.InsufficientPrivilege):
        async with world.tx(world.a, world.a.admin) as conn:
            await conn.execute("truncate marketing_suppressions")
    rows = await world.rows(
        world.a,
        "select reason from marketing_suppressions where organization_id = %s",
        (world.a.id,),
    )
    assert [r["reason"] for r in rows] == ["complaint"]


# --- the existing-customer basis ----------------------------------------------------------


async def test_an_existing_customer_needs_the_opt_out_offer_and_a_customer_company(
    world: World, client: httpx.AsyncClient
) -> None:
    a = world.a
    customer = await world.person(a, address("kund"), company=a.customer, first_name="Kund")
    prospect = await world.person(a, address("prospekt"), company=a.prospect, first_name="Pros")
    await world.sign_in(client, a.member)
    body = {"customer_since": "2024-03-01", "opt_out_offered_at_collection": True}

    no_offer = await client.post(
        url(a, f"/people/{customer}/newsletter/existing-customer"),
        json={**body, "opt_out_offered_at_collection": False},
    )
    not_customer = await client.post(
        url(a, f"/people/{prospect}/newsletter/existing-customer"), json=body
    )
    created = await client.post(
        url(a, f"/people/{customer}/newsletter/existing-customer"), json=body
    )
    again = await client.post(url(a, f"/people/{customer}/newsletter/existing-customer"), json=body)

    assert no_offer.status_code == 422 and no_offer.json()["error"]["code"] == "opt_out_not_offered"
    assert not_customer.status_code == 422
    assert not_customer.json()["error"]["code"] == "company_not_customer"
    assert created.status_code == 200, created.text
    state = created.json()
    assert state["status"] == "subscribed" and state["in_audience"] is True
    assert state["consent"]["basis"] == "existing_customer"
    assert state["consent"]["customer_since"] == "2024-03-01"
    assert state["consent"]["attested_by_user_id"] == str(a.member)
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "newsletter_consent_active"
    assert await consents(world, a, prospect) == []

    ended = await client.delete(url(a, f"/people/{customer}/newsletter/existing-customer"))

    assert ended.status_code == 200, ended.text
    assert ended.json()["status"] == "not_subscribed" and ended.json()["suppressed"] is False
    [row] = await consents(world, a, customer)
    assert row["status"] == "withdrawn" and row["withdrawal_source"] == "crm_manual"
    assert await suppressions(world, a, row["email"]) == []
    assert await world.audience(a) == set()


async def test_an_address_that_opted_out_cannot_be_made_an_existing_customer(
    world: World,
) -> None:
    email = address("sanej")
    person = await world.person(world.a, email, company=world.a.customer)
    await world.run(
        world.a,
        lambda conn: consent.suppress(
            conn,
            world.settings,
            world.a.id,
            email,
            reason="unsubscribed",
            source="esp_unsubscribe",
            actor_user_id=None,
        ),
    )

    with pytest.raises(ApiError) as refused:
        await existing_customer(world, world.a, person)

    assert refused.value.code == "newsletter_suppressed"


# --- the API -------------------------------------------------------------------------------


async def test_a_member_opts_a_contact_out_of_everything(
    world: World, client: httpx.AsyncClient
) -> None:
    a = world.a
    primary, other = address("primar"), address("privat")
    person = await world.person(a, primary, company=a.customer)
    async with world.tx(a, a.member) as conn:
        await conn.execute(
            "insert into person_emails (organization_id, person_id, email, is_primary)"
            " values (%s, %s, %s, false)",
            (a.id, person, other),
        )
    await subscribe(world, a, person, primary)
    await world.sign_in(client, a.reader)
    refused = await client.post(url(a, f"/people/{person}/newsletter/opt-out"), json={})
    await world.sign_in(client, a.member)

    response = await client.post(
        url(a, f"/people/{person}/newsletter/opt-out"), json={"note": "Bad om att slippa"}
    )

    assert refused.status_code == 403
    assert response.status_code == 200, response.text
    state = response.json()
    assert state["status"] == "suppressed" and state["in_audience"] is False
    assert state["batch_draft_skip_reason"] == "suppressed"
    assert {s["reason"] for s in state["suppressions"]} == {"manual_opt_out"}
    assert len(state["suppressions"]) == 2
    assert len(await suppressions(world, a, primary)) == 1
    assert len(await suppressions(world, a, other)) == 1
    [row] = await consents(world, a, person)
    assert row["status"] == "withdrawn" and row["withdrawal_source"] == "crm_manual"
    actions = await audit_actions(world, a)
    [opted] = [x for x in actions if x["action"] == "newsletter.opted_out"]
    assert {k: v for k, v in opted["metadata"].items() if v is not None} == {
        "person_id": str(person),
        "count": 2,
    }
    assert opted["actor_user_id"] == a.member


async def test_ip_address_and_user_agent_are_for_admins_only(
    world: World, client: httpx.AsyncClient
) -> None:
    email = address("ip")
    person = await world.person(world.a, email)
    await world.run(
        world.a,
        lambda conn: consent.record_signup(
            conn,
            world.settings,
            world.a.id,
            email=email,
            person_id=person,
            consent_text=TEXT,
            consent_text_version="1",
            source="website_form",
            ip_address="192.0.2.7",
            user_agent="Testläsare/2.0",
        ),
    )

    await world.sign_in(client, world.a.member)
    as_member = await client.get(url(world.a, f"/people/{person}/newsletter"))
    await world.sign_in(client, world.a.admin)
    as_admin = await client.get(url(world.a, f"/people/{person}/newsletter"))

    assert as_member.status_code == 200 and as_admin.status_code == 200
    assert as_member.json()["status"] == "pending"
    assert "ip_address" not in as_member.json()["consent"]
    assert "192.0.2.7" not in as_member.text and "Testläsare" not in as_member.text
    assert as_admin.json()["consent"]["ip_address"] == "192.0.2.7"
    assert as_admin.json()["consent"]["user_agent"] == "Testläsare/2.0"


async def test_store_consent_ip_is_an_audited_admin_setting(
    world: World, client: httpx.AsyncClient
) -> None:
    a = world.a
    path = url(a, "/settings/newsletter/general")
    await world.sign_in(client, a.member)
    member_read = await client.get(path)
    member_write = await client.put(path, json={"store_consent_ip": False})
    await world.sign_in(client, a.admin)
    default = await client.get(path)

    saved = await client.put(path, json={"store_consent_ip": False})
    email = address("utanip")
    row = await world.run(
        a,
        lambda conn: consent.record_signup(
            conn,
            world.settings,
            a.id,
            email=email,
            person_id=None,
            consent_text=TEXT,
            consent_text_version="1",
            source="website_form",
            ip_address="192.0.2.8",
            user_agent="Testläsare/3.0",
        ),
    )

    assert member_read.status_code == 403 and member_write.status_code == 403
    assert default.json() == {"settings": {"store_consent_ip": True}}
    assert saved.status_code == 200 and saved.json() == {"settings": {"store_consent_ip": False}}
    assert row["ip_address"] is None and row["user_agent"] is None
    history = await world.rows(
        a,
        "select field, old_value, new_value, actor_user_id from record_events"
        " where organization_id = %s and entity_type = 'organization'"
        " and field = 'settings.newsletter'",
        (a.id,),
    )
    assert history and history[-1]["new_value"] == {"store_consent_ip": False}
    assert history[-1]["actor_user_id"] == a.admin
    assert any(
        x["action"] == "org.settings_updated" and x["metadata"]["section"] == "newsletter"
        for x in await audit_actions(world, a)
    )


async def test_the_suppression_list_endpoints_are_admin_only_and_show_no_address(
    world: World, client: httpx.AsyncClient
) -> None:
    a = world.a
    blocked, unsubscribed, unknown = address("blockad"), address("avreg"), address("okand")
    await world.run(
        a,
        lambda conn: consent.suppress(
            conn,
            world.settings,
            a.id,
            unsubscribed,
            reason="unsubscribed",
            source="esp_unsubscribe",
            actor_user_id=None,
        ),
    )
    await world.sign_in(client, a.member)
    member_list = await client.get(url(a, "/newsletter/suppressions"))
    member_check = await client.post(
        url(a, "/newsletter/suppressions/check"), json={"email": blocked}
    )
    member_block = await client.post(url(a, "/newsletter/suppressions"), json={"email": blocked})
    await world.sign_in(client, a.admin)

    block = await client.post(
        url(a, "/newsletter/suppressions"), json={"email": blocked, "note": "Bad per telefon"}
    )
    # Blocking it again (another spelling, a second click): the live row, nothing added.
    again = await client.post(url(a, "/newsletter/suppressions"), json={"email": blocked.upper()})
    # An address suppressed for another reason is not blocked a second time either.
    already_out = await client.post(
        url(a, "/newsletter/suppressions"), json={"email": unsubscribed}
    )
    listed = await client.get(url(a, "/newsletter/suppressions"))
    filtered = await client.get(
        url(a, "/newsletter/suppressions"), params={"reason": "admin_block"}
    )
    paged = await client.get(url(a, "/newsletter/suppressions"), params={"limit": 1, "offset": 1})
    bad_filter = await client.get(url(a, "/newsletter/suppressions"), params={"reason": "nej"})
    hit = await client.post(
        url(a, "/newsletter/suppressions/check"), json={"email": blocked.upper()}
    )
    miss = await client.post(url(a, "/newsletter/suppressions/check"), json={"email": unknown})

    assert {member_list.status_code, member_check.status_code, member_block.status_code} == {403}
    assert block.status_code == 201, block.text
    assert block.json()["suppression"]["reason"] == "admin_block"
    assert block.json()["already_suppressed"] is False
    assert again.status_code == 200, again.text
    assert again.json()["already_suppressed"] is True
    assert again.json()["suppression"]["id"] == block.json()["suppression"]["id"]
    assert again.json()["suppression"]["note"] == "Bad per telefon"
    assert already_out.status_code == 200
    assert already_out.json()["suppression"]["reason"] == "unsubscribed"
    assert listed.json()["total"] == 2 and len(listed.json()["items"]) == 2
    assert [i["reason"] for i in filtered.json()["items"]] == ["admin_block"]
    assert paged.json()["total"] == 2 and len(paged.json()["items"]) == 1
    assert bad_filter.status_code == 422
    for item in listed.json()["items"]:
        assert len(item["hash_prefix"]) == 12
    for response in (block, listed, hit, miss):
        assert "@" not in response.text and "exempel" not in response.text
    assert hit.json()["suppressed"] is True and hit.json()["reason"] == "admin_block"
    assert hit.json()["created_at"]
    assert miss.json() == {"suppressed": False, "reason": None, "created_at": None}
    actions = [x["action"] for x in await audit_actions(world, a)]
    assert actions.count("newsletter.suppression_added") == 1
    assert actions.count("newsletter.suppression_checked") == 2


async def test_the_check_is_rate_limited(world: World, client: httpx.AsyncClient) -> None:
    await world.sign_in(client, world.a.admin)
    statuses = [
        (
            await client.post(
                url(world.a, "/newsletter/suppressions/check"), json={"email": f"x{i}@exempel.test"}
            )
        ).status_code
        for i in range(31)
    ]

    assert statuses[:30] == [200] * 30 and statuses[30] == 429


async def test_every_mutating_endpoint_writes_an_audit_row(
    world: World, client: httpx.AsyncClient
) -> None:
    a = world.a
    person = await world.person(a, address("granskad"), company=a.customer)
    await world.sign_in(client, a.admin)
    body = {"customer_since": "2024-03-01", "opt_out_offered_at_collection": True}
    calls = [
        ("POST", f"/people/{person}/newsletter/existing-customer", body),
        ("DELETE", f"/people/{person}/newsletter/existing-customer", None),
        ("POST", f"/people/{person}/newsletter/opt-out", {"note": None}),
        ("POST", "/newsletter/suppressions", {"email": address("spärr")}),
        ("POST", "/newsletter/suppressions/check", {"email": address("koll")}),
        ("PUT", "/settings/newsletter/general", {"store_consent_ip": False}),
    ]
    for method, path, payload in calls:
        response = await client.request(method, url(a, path), json=payload)
        assert response.status_code < 300, (method, path, response.text)

    actions = await audit_actions(world, a)
    requests = {(x["http_method"], x["route"]) for x in actions if x["action"] == "http.request"}
    for method, path, _ in calls:
        route = "/api/o/{org_slug}" + path.replace(str(person), "{person_id}")
        assert (method, route) in requests, (method, route)
    semantic = {x["action"] for x in actions}
    assert {
        "newsletter.existing_customer_set",
        "newsletter.existing_customer_withdrawn",
        "newsletter.opted_out",
        "newsletter.suppression_added",
        "newsletter.suppression_checked",
        "org.settings_updated",
    } <= semantic
    raw = json.dumps([x["metadata"] for x in actions])
    assert "@" not in raw and "exempel" not in raw


# --- the contact's timeline --------------------------------------------------------------


async def test_every_consent_change_is_on_the_contact_timeline(
    world: World, client: httpx.AsyncClient
) -> None:
    a = world.a
    email = address("historik")
    person = await world.person(a, email, company=a.customer)
    subscribed = await subscribe(world, a, person, email)  # the system: a website signup
    await world.sign_in(client, a.member)
    await client.post(url(a, f"/people/{person}/newsletter/opt-out"), json={})

    timeline = (await client.get(url(a, f"/timeline/person/{person}"))).json()
    own = (await client.get(url(a, f"/timeline/marketing_consent/{subscribed['id']}"))).json()

    children = {
        item["payload"]["message_key"]: item
        for item in timeline["items"]
        if item["kind"] == "child" and item["payload"]["message_key"].startswith("newsletter.")
    }
    assert set(children) == {
        "newsletter.child.consentRequested",
        "newsletter.child.consentConfirmed",
        "newsletter.child.consentWithdrawn.crm_manual",
        "newsletter.child.suppressed.manual_opt_out",
    }
    withdrawn = children["newsletter.child.consentWithdrawn.crm_manual"]
    assert withdrawn["actor"]["type"] == "user" and withdrawn["actor"]["user_id"] == str(a.member)
    assert withdrawn["payload"]["params"] == {"from": "confirmed", "to": "withdrawn"}
    assert withdrawn["occurred_at"]
    confirmed = children["newsletter.child.consentConfirmed"]
    assert confirmed["actor"]["type"] == "system"
    assert confirmed["payload"]["params"] == {"from": "pending", "to": "confirmed"}
    suppressed = children["newsletter.child.suppressed.manual_opt_out"]
    assert suppressed["actor"]["user_id"] == str(a.member)
    # The consent's own history: every field, old and new value, actor and time.
    changes = [
        (change["field"], change["old"], change["new"], item["actor"]["type"])
        for item in own["items"]
        if item["kind"] == "history"
        for change in item["payload"]["changes"]
    ]
    assert ("status", "pending", "confirmed", "system") in changes
    assert ("status", "confirmed", "withdrawn", "user") in changes
    assert ("withdrawal_source", None, "crm_manual", "user") in changes
    assert "192.0.2" not in json.dumps(own) and "email_hash" not in json.dumps(own)


async def test_an_existing_customer_attestation_is_on_the_timeline_with_its_actor(
    world: World, client: httpx.AsyncClient
) -> None:
    a = world.a
    person = await world.person(a, address("intygad"), company=a.customer)
    await world.sign_in(client, a.member)
    await client.post(
        url(a, f"/people/{person}/newsletter/existing-customer"),
        json={"customer_since": "2023-05-01", "opt_out_offered_at_collection": True},
    )
    await client.delete(url(a, f"/people/{person}/newsletter/existing-customer"))

    timeline = (await client.get(url(a, f"/timeline/person/{person}"))).json()

    keys = [
        (i["payload"]["message_key"], i["actor"]["user_id"])
        for i in timeline["items"]
        if i["kind"] == "child" and i["payload"]["message_key"].startswith("newsletter.")
    ]
    assert ("newsletter.child.existingCustomerSet", str(a.member)) in keys
    assert ("newsletter.child.existingCustomerEnded", str(a.member)) in keys
    assert not any(k.startswith("newsletter.child.suppressed") for k, _ in keys)


# --- the GDPR erasure (#116) ----------------------------------------------------------------


async def _erase(world: World, side: Side, person: uuid.UUID, reason: str, journal_dir: Path):  # type: ignore[no-untyped-def]
    async with in_context(world.app, org_id=side.id, user_id=side.admin) as conn:
        return await erasure.erase(
            conn,
            world.settings,
            side.id,
            person,
            reason=reason,
            note=None,
            actor_user_id=side.admin,
            journal_dir=journal_dir,
        )


async def test_an_erasure_removes_the_consents_and_suppresses_every_address(
    world: World, client: httpx.AsyncClient, journal_dir: Path
) -> None:
    a, b = world.a, world.b
    primary, lifted, blocked = address("radera"), address("lyft"), address("blockad")
    person = await world.person(a, primary, first_name="Raderas")
    twin = await world.person(b, primary, first_name="Raderas")
    async with world.tx(a, a.member) as conn:
        for extra in (lifted, blocked):
            await conn.execute(
                "insert into person_emails (organization_id, person_id, email, is_primary)"
                " values (%s, %s, %s, false)",
                (a.id, person, extra),
            )
    # Earlier suppressions: one lifted by a later confirmation, one still open.
    await world.run(
        a,
        lambda conn: consent.suppress(
            conn,
            world.settings,
            a.id,
            lifted,
            reason="unsubscribed",
            source="esp_unsubscribe",
            actor_user_id=None,
        ),
    )
    await subscribe(world, a, None, lifted)  # lifts it; a signup never linked to the contact
    await world.run(
        a,
        lambda conn: consent.suppress(
            conn,
            world.settings,
            a.id,
            blocked,
            reason="complaint",
            source="esp_complaint",
            actor_user_id=None,
        ),
    )
    await world.run(
        a,
        lambda conn: consent.record_signup(
            conn,
            world.settings,
            a.id,
            email=primary,
            person_id=person,
            consent_text=TEXT,
            consent_text_version="1",
            source="website_form",
            ip_address="192.0.2.9",
            user_agent="Testläsare/4.0",
        ),
    )
    await subscribe(world, b, twin, primary)
    before = {e: await suppressions(world, a, e) for e in (lifted, blocked)}

    result = await _erase(world, a, person, "subject_request", journal_dir)

    assert result.counts["newsletter_consents"] == 2
    left = await world.rows(
        a,
        "select count(*) as n from marketing_consents where organization_id = %s and"
        " (person_id = %s or email_hash = any(%s))",
        (a.id, person, [email_hash(world.settings, a.id, e) for e in (primary, lifted, blocked)]),
    )
    assert left == [{"n": 0}]
    [erased] = await suppressions(world, a, primary)
    assert erased["reason"] == "erased" and erased["created_by_user_id"] == a.admin
    lifted_rows = await suppressions(world, a, lifted)
    assert lifted_rows[0] == before[lifted][0]  # the old row exactly as it was
    assert [r["reason"] for r in lifted_rows] == ["unsubscribed", "erased"]
    assert await suppressions(world, a, blocked) == before[blocked]  # open: nothing added
    # The other organization is its own controller: untouched.
    assert [c["status"] for c in await consents(world, b, twin)] == ["confirmed"]
    assert await suppressions(world, b, primary) == []

    # The person comes back (an import outside the CRM's checks, a restore): suppressed.
    await world.sign_in(client, a.member)
    recreated = await client.post(
        url(a, "/people"), json={"first_name": "Igen", "emails": [{"email": primary}]}
    )
    again = await world.person(a, primary, first_name="Igen")
    state = (await client.get(url(a, f"/people/{again}/newsletter"))).json()

    assert recreated.status_code == 409  # the GDPR suppression list (#116) refuses it
    assert state["status"] == "suppressed" and state["batch_draft_skip_reason"] == "suppressed"
    assert state["suppressions"][0]["reason"] == "erased"
    found = await world.run(a, lambda conn: is_suppressed(conn, world.settings, a.id, primary))
    assert found is not None and found.reason == "erased"


async def test_an_unconfirmed_signup_purge_adds_no_suppression(
    world: World, client: httpx.AsyncClient, journal_dir: Path
) -> None:
    a = world.a
    email = address("obekraftad")
    person = await world.person(a, email, first_name="Obekräftad")
    await world.run(
        a,
        lambda conn: consent.record_signup(
            conn,
            world.settings,
            a.id,
            email=email,
            person_id=person,
            consent_text=TEXT,
            consent_text_version="1",
            source="website_form",
        ),
    )

    result = await _erase(world, a, person, erasure.UNCONFIRMED_SIGNUP_PURGE, journal_dir)

    assert result.counts["newsletter_consents"] == 1
    assert await consents(world, a, person) == []
    assert await suppressions(world, a, email) == []
    gdpr = await world.rows(
        a, "select count(*) as n from gdpr_suppressions where organization_id = %s", (a.id,)
    )
    assert gdpr == [{"n": 0}]
    [entry] = list(journal.read(journal_dir))
    assert entry.suppress is False and entry.email_hashes == ()
    [log] = await world.rows(
        a, "select reason from gdpr_erasure_log where organization_id = %s", (a.id,)
    )
    assert log["reason"] == "unconfirmed_signup_purge"
    # They may sign up again, and be a contact again.
    await world.sign_in(client, a.member)
    back = await client.post(
        url(a, "/people"), json={"first_name": "Igen", "emails": [{"email": email}]}
    )
    assert back.status_code == 201, back.text
    assert await world.run(a, lambda conn: is_suppressed(conn, world.settings, a.id, email)) is None


async def test_the_admin_dialog_cannot_choose_the_purge_reason(
    world: World, client: httpx.AsyncClient
) -> None:
    person = await world.person(world.a, address("dialog"))
    await world.sign_in(client, world.a.admin)

    response = await client.post(
        url(world.a, "/gdpr/erasures"),
        json={
            "contact_id": str(person),
            "reason": erasure.UNCONFIRMED_SIGNUP_PURGE,
            "confirmation": erasure.CONFIRMATION,
        },
    )

    assert response.status_code == 422


# --- the IP purge ----------------------------------------------------------------------------


async def _consent(
    world: World,
    side: Side,
    *,
    status: str,
    ended: datetime | None,
    requested: datetime,
) -> uuid.UUID:
    async with in_context(world.owner, org_id=side.id):
        cur = await world.owner.execute(
            "insert into marketing_consents (organization_id, email_hash, email, basis, status,"
            " source, consent_text, ip_address, user_agent, requested_at, confirmed_at,"
            " withdrawn_at, withdrawal_source, expired_at)"
            " values (%s, %s, %s, 'double_opt_in', %s, 'website_form', %s, '192.0.2.50',"
            " 'Testläsare/5.0', %s, %s, %s, %s, %s) returning id",
            (
                side.id,
                uuid.uuid4().hex * 2,
                address("purge"),
                status,
                TEXT,
                requested,
                requested if status in ("confirmed", "withdrawn") else None,
                ended if status == "withdrawn" else None,
                "esp_unsubscribe" if status == "withdrawn" else None,
                ended if status == "expired" else None,
            ),
        )
        row = await cur.fetchone()
    assert row is not None
    value: uuid.UUID = row["id"]
    return value


async def test_the_ip_purge_clears_only_consents_that_ended_over_24_months_ago(
    world: World,
) -> None:
    a, b = world.a, world.b
    old_withdrawn = await _consent(
        world, a, status="withdrawn", ended=months_ago(25), requested=months_ago(40)
    )
    old_expired = await _consent(
        world, a, status="expired", ended=months_ago(25), requested=months_ago(26)
    )
    recent = await _consent(
        world, a, status="withdrawn", ended=months_ago(23), requested=months_ago(40)
    )
    active = await _consent(world, a, status="confirmed", ended=None, requested=months_ago(40))
    foreign = await _consent(
        world, b, status="withdrawn", ended=months_ago(25), requested=months_ago(40)
    )
    sides = {
        side.id: OrgSide(name, side.id, side.slug)
        for side, name in ((a, "Nyhetsbrev A"), (b, "Nyhetsbrev B"))
    }

    with clock.freeze(NOW):
        result = await assert_job_isolated(
            world.owner, consent_ip_purge, {"db": world.db}, org_a=sides[a.id], org_b=sides[b.id]
        )

    assert result == {"purged": 2}
    rows = {
        r["id"]: (r["ip_address"], r["user_agent"])
        for r in await world.rows(
            a,
            "select id, ip_address, user_agent from marketing_consents where organization_id = %s",
            (a.id,),
        )
    }
    assert rows[old_withdrawn] == (None, None) and rows[old_expired] == (None, None)
    assert rows[recent][0] is not None and rows[active][0] is not None
    [entry] = [
        x for x in await audit_actions(world, a) if x["action"] == "newsletter.consent_ip_purged"
    ]
    assert {k: v for k, v in entry["metadata"].items() if v is not None} == {"count": 2}
    assert entry["actor_user_id"] is None
    history = await world.rows(
        a,
        "select count(*) as n from record_events where organization_id = %s"
        " and entity_type = 'marketing_consent' and (old_value::text like '%%192.0.2%%'"
        " or new_value::text like '%%192.0.2%%')",
        (a.id,),
    )
    assert history == [{"n": 0}]

    with clock.freeze(NOW):
        swept = await purge_all(world.db)

    assert swept["purged"] >= 1
    [still] = await world.rows(
        b, "select ip_address from marketing_consents where id = %s", (foreign,)
    )
    assert still["ip_address"] is None


# --- isolation (R3) --------------------------------------------------------------------------


async def test_another_organization_sees_nothing_of_it(
    world: World, client: httpx.AsyncClient
) -> None:
    a, b = world.a, world.b
    email = address("isolerad")
    person = await world.person(a, email, company=a.customer)
    await subscribe(world, a, person, email)
    await world.run(
        a,
        lambda conn: consent.suppress(
            conn,
            world.settings,
            a.id,
            address("annan"),
            reason="admin_block",
            source="crm_admin",
            actor_user_id=None,
        ),
    )
    await world.sign_in(client, b.admin)
    body = {"customer_since": "2024-03-01", "opt_out_offered_at_collection": True}

    responses = [
        await client.get(url(b, f"/people/{person}/newsletter")),
        await client.post(url(b, f"/people/{person}/newsletter/opt-out"), json={}),
        await client.post(url(b, f"/people/{person}/newsletter/existing-customer"), json=body),
        await client.delete(url(b, f"/people/{person}/newsletter/existing-customer")),
    ]
    listed = await client.get(url(b, "/newsletter/suppressions"))
    checked = await client.post(url(b, "/newsletter/suppressions/check"), json={"email": email})
    crossed = await client.get(url(a, f"/people/{person}/newsletter"))

    assert [r.status_code for r in responses] == [404, 404, 404, 404]
    assert listed.json()["total"] == 0 and listed.json()["items"] == []
    assert checked.json()["suppressed"] is False
    assert crossed.status_code in (403, 404)
    [still] = await consents(world, a, person)
    assert still["status"] == "confirmed"
    assert await world.audience(b) == set()
    async with world.tx(b, b.admin) as conn:
        cur = await conn.execute(
            "select (select count(*) from marketing_consents) as consents,"
            " (select count(*) from marketing_suppressions) as suppressions"
        )
        assert await cur.fetchone() == {"consents": 0, "suppressions": 0}
