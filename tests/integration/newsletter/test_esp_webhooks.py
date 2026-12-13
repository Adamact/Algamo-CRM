"""ESP webhooks and the nightly reconciliation (#142), against a real Postgres with the
fake ESP: the public endpoint's checks, what each event does, idempotency, out-of-order
events, isolation between organizations and the reconciliation. Fictional data (R2)."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from crm.core.config import get_settings
from crm.core.db import Database
from crm.gdpr.email_hash import email_hash
from crm.newsletter import consent
from crm.newsletter.eligibility import batch_draft_skip_reason
from crm.newsletter.esp_events import process_event, reconcile_org
from crm.security.keyring import keyring_from_settings
from integration.tenancy import in_context

from .conftest import DUMMY, Esp, Side, World, address, connect, connection
from .test_eligibility import subscribe

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("esp_keys")]

TEXT = "Ja tack, jag vill få nyhetsbrevet från Exempelbolaget."


async def register(
    world: World, client: httpx.AsyncClient, side: Side, esp: Esp, key: str = DUMMY
) -> tuple[uuid.UUID, str]:
    """Connect the side and register its webhook; returns (connection id, token)."""
    await connect(world, client, side, key)
    response = await client.post(f"/api/o/{side.slug}/settings/newsletter/esp/webhook")
    assert response.status_code == 200, response.text
    (webhook,) = esp.of(key).webhooks.values()
    assert webhook.secret not in response.text
    return (await connection(world, side))["id"], webhook.secret


async def deliver(
    client: httpx.AsyncClient, connection_id: uuid.UUID, token: str | None, body: Any
) -> httpx.Response:
    client.cookies.clear()
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return await client.post(
        f"/api/webhooks/esp/{connection_id}", content=json.dumps(body), headers=headers
    )


async def drain(world: World, db: Database, esp: Esp, app: FastAPI) -> list[Any]:
    """Run the queued `esp_webhook_process` jobs, as the worker would."""
    settings = get_settings()
    keyring = keyring_from_settings(settings)
    outcomes = []
    jobs, app.state.queue.jobs = app.state.queue.jobs, []
    for job in jobs:
        if job["job"] != "esp_webhook_process":
            continue
        outcomes.append(
            await process_event(
                db,
                settings,
                keyring,
                esp.factory,
                uuid.UUID(job["org_id"]),
                uuid.UUID(job["event_id"]),
            )
        )
    return outcomes


def event(kind: str, email: str, at: datetime | None = None) -> dict[str, Any]:
    when = at or datetime.now(UTC)
    return {"event": kind, "email": email, "ts_event": int(when.timestamp()), "id": 1}


async def events(world: World, side: Side) -> list[dict[str, Any]]:
    return await world.rows(
        side,
        "select * from esp_webhook_events where organization_id = %s order by received_at",
        (side.id,),
    )


async def suppressions(world: World, side: Side, email: str) -> list[str]:
    rows = await world.rows(
        side,
        "select reason from marketing_suppressions where organization_id = %s"
        " and email_hash = %s and lifted_at is null",
        (side.id, email_hash(world.settings, side.id, email)),
    )
    return [row["reason"] for row in rows]


async def consents(world: World, side: Side, email: str) -> list[dict[str, Any]]:
    return await world.rows(
        side,
        "select id, status, withdrawal_source from marketing_consents"
        " where organization_id = %s and email_hash = %s order by created_at",
        (side.id, email_hash(world.settings, side.id, email)),
    )


# --- the endpoint --------------------------------------------------------------------------


async def test_a_wrong_or_foreign_token_and_unknown_ids_store_nothing(
    world: World, client: httpx.AsyncClient, esp: Esp, app: FastAPI
) -> None:
    a, b = world.a, world.b
    a_id, a_token = await register(world, client, a, esp)
    b_id, b_token = await register(world, client, b, esp, "fiktiv-brevo-nyckel-b999")
    body = event("unsubscribed", address("x"))

    assert (await deliver(client, a_id, None, body)).status_code == 401
    assert (await deliver(client, a_id, "fiktiv-fel", body)).status_code == 401
    assert (await deliver(client, b_id, a_token, body)).status_code == 401
    assert (await deliver(client, uuid.uuid4(), a_token, body)).status_code == 404
    assert await events(world, a) == [] and await events(world, b) == []
    assert app.state.queue.jobs == []

    # A disconnected connection answers 404, its old token included.
    await world.sign_in(client, b.admin)
    assert (await client.delete(f"/api/o/{b.slug}/settings/newsletter/esp")).status_code == 200
    assert (await deliver(client, b_id, b_token, body)).status_code == 404
    assert await events(world, b) == []


async def test_the_same_webhook_twice_is_applied_once(
    world: World, client: httpx.AsyncClient, esp: Esp, db: Database, app: FastAPI
) -> None:
    a = world.a
    conn_id, token = await register(world, client, a, esp)
    email = address("dubbel")
    await subscribe(world, a, await world.person(a, email), email)
    body = event("unsubscribed", email)

    first = await deliver(client, conn_id, token, body)
    second = await deliver(client, conn_id, token, body)

    assert first.json() == {"received": 1, "queued": 1}
    assert second.json() == {"received": 1, "queued": 0}
    outcomes = await drain(world, db, esp, app)
    assert [o.result for o in outcomes] == ["applied"]
    assert await suppressions(world, a, email) == ["unsubscribed"]
    assert len(await events(world, a)) == 1


async def test_an_unsubscribe_withdraws_suppresses_and_leaves_no_address(
    world: World, client: httpx.AsyncClient, esp: Esp, db: Database, app: FastAPI
) -> None:
    a = world.a
    conn_id, token = await register(world, client, a, esp)
    email = address("avregistrerad")
    person = await world.person(a, email)
    await subscribe(world, a, person, email)
    assert person in await world.audience(a)

    await deliver(client, conn_id, token, event("unsubscribed", email))
    await drain(world, db, esp, app)

    (row,) = await consents(world, a, email)
    assert (row["status"], row["withdrawal_source"]) == ("withdrawn", "esp_unsubscribe")
    assert await suppressions(world, a, email) == ["unsubscribed"]
    assert person not in await world.audience(a)
    reason = await world.run(
        a, lambda conn: batch_draft_skip_reason(conn, world.settings, a.id, person)
    )
    assert reason == "suppressed"
    # The consent's history: changed by the system, the newsletter sync.
    history = await world.rows(
        a,
        "select actor_user_id, source, new_value from record_events"
        " where entity_type = 'marketing_consent' and entity_id = %s and field = 'status'",
        (row["id"],),
    )
    (withdrawal,) = [h for h in history if h["new_value"] == "withdrawn"]
    assert withdrawal["actor_user_id"] is None and withdrawal["source"] == "newsletter_sync"
    audits = await world.rows(
        a,
        "select actor_user_id, metadata from audit_log where organization_id = %s"
        " and action = 'esp.event_applied'",
        (a.id,),
    )
    assert [(x["actor_user_id"], x["metadata"]["event_type"]) for x in audits] == [
        (None, "unsubscribed")
    ]
    # After processing: no address, no payload.
    (stored,) = await events(world, a)
    assert stored["result"] == "applied"
    assert email not in json.dumps(stored, default=str)
    assert (await connection(world, a))["sync_requested_at"] is not None


async def test_a_bounce_and_a_complaint_suppress_with_their_reason(
    world: World, client: httpx.AsyncClient, esp: Esp, db: Database, app: FastAPI
) -> None:
    a = world.a
    conn_id, token = await register(world, client, a, esp)
    bounced, complained = address("studs"), address("spam")
    await subscribe(world, a, await world.person(a, bounced, first_name="Studs"), bounced)
    owned = await world.person(a, complained, first_name="Spam")
    await subscribe(world, a, owned, complained)
    async with in_context(world.owner, org_id=a.id):
        await world.owner.execute(
            "update people set owner_user_id = %s where id = %s", (a.member, owned)
        )

    await deliver(
        client, conn_id, token, [event("hard_bounce", bounced), event("spam", complained)]
    )
    await drain(world, db, esp, app)

    assert await suppressions(world, a, bounced) == ["hard_bounce"]
    assert await suppressions(world, a, complained) == ["complaint"]
    notices = await world.rows(
        a,
        "select recipient_user_id, type, entity_id from notifications where organization_id = %s",
        (a.id,),
    )
    assert [(n["recipient_user_id"], n["type"], n["entity_id"]) for n in notices] == [
        (a.member, "newsletter_complaint", owned)
    ]
    (person,) = await world.rows(a, "select do_not_contact from people where id = %s", (owned,))
    assert person["do_not_contact"] is False


async def test_an_unknown_address_is_still_suppressed_by_hash(
    world: World, client: httpx.AsyncClient, esp: Esp, db: Database, app: FastAPI
) -> None:
    a = world.a
    conn_id, token = await register(world, client, a, esp)
    email = address("okand")

    await deliver(client, conn_id, token, event("unsubscribed", email))
    await drain(world, db, esp, app)

    assert await suppressions(world, a, email) == ["unsubscribed"]
    # A contact created later with the address is blocked.
    person = await world.person(a, email)
    reason = await world.run(
        a, lambda conn: batch_draft_skip_reason(conn, world.settings, a.id, person)
    )
    assert reason == "suppressed"


async def test_a_list_addition_confirms_only_what_the_esp_confirms(
    world: World, client: httpx.AsyncClient, esp: Esp, db: Database, app: FastAPI
) -> None:
    a = world.a
    conn_id, token = await register(world, client, a, esp)
    email = address("doi")
    person = await world.person(a, email)
    pending = await world.run(
        a,
        lambda conn: consent.record_signup(
            conn,
            world.settings,
            a.id,
            email=email,
            person_id=person,
            consent_text=TEXT,
            consent_text_version="2026-11",
            source="website_form",
        ),
    )

    # Not on the list in the ESP yet: a forged or early webhook confirms nothing.
    await deliver(client, conn_id, token, event("list_addition", email))
    assert [o.code for o in await drain(world, db, esp, app)] == ["not_on_list_in_esp"]
    assert (await consents(world, a, email))[0]["status"] == "pending"

    fake = esp.of()
    fake.members[fake.lists["Nyhetsbrev"]][email] = {}
    fake.contacts[email] = {}
    later = datetime.now(UTC) + timedelta(seconds=5)
    await deliver(client, conn_id, token, event("list_addition", email, later))
    assert [o.result for o in await drain(world, db, esp, app)] == ["applied"]
    (row,) = await consents(world, a, email)
    assert row["id"] == pending["id"] and row["status"] == "confirmed"
    assert person in await world.audience(a)


async def test_a_late_confirmation_never_reactivates_a_withdrawn_consent(
    world: World, client: httpx.AsyncClient, esp: Esp, db: Database, app: FastAPI
) -> None:
    a = world.a
    conn_id, token = await register(world, client, a, esp)
    email = address("sen")
    person = await world.person(a, email)
    await world.run(
        a,
        lambda conn: consent.record_signup(
            conn,
            world.settings,
            a.id,
            email=email,
            person_id=person,
            consent_text=TEXT,
            consent_text_version="2026-11",
            source="website_form",
        ),
    )
    fake = esp.of()
    fake.members[fake.lists["Nyhetsbrev"]][email] = {}
    fake.contacts[email] = {}
    clicked = datetime.now(UTC) - timedelta(minutes=10)

    await deliver(client, conn_id, token, event("unsubscribed", email))
    await deliver(client, conn_id, token, event("list_addition", email, clicked))
    outcomes = await drain(world, db, esp, app)

    assert [(o.result, o.code) for o in outcomes] == [
        ("applied", None),
        ("ignored", "no_pending_consent"),
    ]
    assert [c["status"] for c in await consents(world, a, email)] == ["withdrawn"]
    assert person not in await world.audience(a)


async def test_an_event_for_one_organization_never_touches_the_other(
    world: World, client: httpx.AsyncClient, esp: Esp, db: Database, app: FastAPI
) -> None:
    a, b = world.a, world.b
    conn_id, token = await register(world, client, a, esp)
    email = address("delad")
    await subscribe(world, a, await world.person(a, email), email)
    b_person = await world.person(b, email)
    await subscribe(world, b, b_person, email)

    await deliver(client, conn_id, token, event("unsubscribed", email))
    await drain(world, db, esp, app)

    assert await suppressions(world, a, email) == ["unsubscribed"]
    assert await suppressions(world, b, email) == []
    assert [c["status"] for c in await consents(world, b, email)] == ["confirmed"]
    assert b_person in await world.audience(b)


async def test_the_address_waits_encrypted_and_a_lost_job_runs_at_night(
    world: World, client: httpx.AsyncClient, esp: Esp, db: Database, app: FastAPI
) -> None:
    a = world.a
    conn_id, token = await register(world, client, a, esp)
    email = address("forlorad")
    await deliver(client, conn_id, token, event("unsubscribed", email))
    (job,) = app.state.queue.jobs
    assert set(job) == {"job", "_job_id", "org_id", "event_id"}
    (stored,) = await events(world, a)
    assert stored["email_enc"] and email not in stored["email_enc"]

    # The job is lost (the queue was down): the nightly run applies the event.
    app.state.queue.jobs = []
    async with in_context(world.owner, org_id=a.id):
        await world.owner.execute(
            "update esp_webhook_events set received_at = now() - interval '1 hour'"
            " where organization_id = %s",
            (a.id,),
        )
    settings = get_settings()
    result = await reconcile_org(db, settings, keyring_from_settings(settings), esp.factory, a.id)

    assert result["retried"] == 1
    assert await suppressions(world, a, email) == ["unsubscribed"]
    (stored,) = await events(world, a)
    assert stored["result"] == "applied" and stored["email_enc"] is None


# --- the reconciliation --------------------------------------------------------------------


async def test_the_reconciliation_applies_a_missed_opt_out_once(
    world: World, client: httpx.AsyncClient, esp: Esp, db: Database
) -> None:
    a = world.a
    await register(world, client, a, esp)
    missed, known = address("missad"), address("kand")
    person = await world.person(a, missed)
    await subscribe(world, a, person, missed)
    await world.run(
        a,
        lambda conn: consent.suppress(
            conn,
            world.settings,
            a.id,
            known,
            reason="unsubscribed",
            source="esp_unsubscribe",
            actor_user_id=None,
        ),
    )
    fake = esp.of()
    fake.opt_out(missed, datetime.now(UTC))
    fake.opt_out(known, datetime.now(UTC))
    settings = get_settings()
    keyring = keyring_from_settings(settings)

    first = await reconcile_org(db, settings, keyring, esp.factory, a.id)
    second = await reconcile_org(db, settings, keyring, esp.factory, a.id)

    assert first == {"checked": 2, "applied": 1, "already": 1}
    assert second == {"checked": 2, "applied": 0, "already": 2}
    assert await suppressions(world, a, missed) == ["unsubscribed"]
    assert person not in await world.audience(a)
    row = await connection(world, a)
    assert row["last_reconciled_at"] is not None and row["reconcile_missed_at"] is not None
    page = (await client.get(f"/api/o/{a.slug}/settings/newsletter/esp")).json()["connection"]
    # An opt-out the webhook never delivered, and no webhook in 30 days: the warning.
    assert page["webhook_warning"] is True
    assert page["last_reconcile_result"] == {"checked": 2, "applied": 0, "already": 2}
    audits = await world.rows(
        a,
        "select metadata from audit_log where organization_id = %s"
        " and action = 'esp.reconcile_completed' order by occurred_at",
        (a.id,),
    )
    assert [x["metadata"]["applied"] for x in audits] == [1, 0]


async def test_old_events_are_purged_and_audited(
    world: World, client: httpx.AsyncClient, esp: Esp, db: Database, app: FastAPI
) -> None:
    a = world.a
    conn_id, token = await register(world, client, a, esp)
    await deliver(client, conn_id, token, event("soft_bounce", address("mjuk")))
    async with in_context(world.owner, org_id=a.id):
        await world.owner.execute(
            "update esp_webhook_events set processed_at = now() - interval '181 days'"
            " where organization_id = %s",
            (a.id,),
        )
    settings = get_settings()
    result = await reconcile_org(db, settings, keyring_from_settings(settings), esp.factory, a.id)
    assert result["purged"] == 1
    assert await events(world, a) == []


# --- the settings ---------------------------------------------------------------------------


async def test_rotating_the_token_stops_the_old_one_and_members_get_403(
    world: World, client: httpx.AsyncClient, esp: Esp, db: Database, app: FastAPI
) -> None:
    a = world.a
    conn_id, old = await register(world, client, a, esp)
    rotated = await client.post(f"/api/o/{a.slug}/settings/newsletter/esp/webhook/rotate")
    assert rotated.status_code == 200
    (webhook,) = esp.of().webhooks.values()
    new = webhook.secret
    assert new != old and new not in rotated.text
    assert rotated.json()["connection"]["webhook_registered"] is True
    row = await connection(world, a)
    assert new not in json.dumps(row, default=str)

    body = event("unsubscribed", address("rotation"))
    assert (await deliver(client, conn_id, old, body)).status_code == 401
    assert (await deliver(client, conn_id, new, body)).status_code == 200

    await world.sign_in(client, a.member)
    base = f"/api/o/{a.slug}/settings/newsletter/esp/webhook"
    responses = [await client.post(base), await client.post(f"{base}/rotate")]
    assert [r.status_code for r in responses] == [403, 403]
    history = await world.rows(
        a,
        "select field from record_events where entity_type = 'esp_connection' and entity_id = %s",
        (conn_id,),
    )
    assert "webhook_token_hash" not in {h["field"] for h in history}
