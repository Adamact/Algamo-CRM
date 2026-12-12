"""Outgoing webhooks (#137): settings, the transactional outbox, the dispatcher, retries,
auto-disable, retention and GDPR erasure.

Fictional data only (R2): `example.com` hosts and Swedish company names. No request
leaves the test: the dispatcher posts through an httpx MockTransport.
"""

import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI

from crm.core import clock
from crm.core.config import get_settings
from crm.core.db import Database
from crm.security.keyring import keyring_from_settings
from crm.tenant.tx import system_tx
from crm.webhooks import dispatcher, signing
from crm.webhooks.retention import erase_webhook_data_for_person, run_purge
from crm.worker.queue import job_arguments
from integration.conftest import AppConnection, HarnessDatabase
from integration.kunder.test_deals import _seeded, move, stages
from integration.tenancy import in_context
from integration.test_members import Org, as_user

pytestmark = pytest.mark.integration

PUBLIC = "93.184.215.14"
URL = "https://hooks.example.com/crm"


async def public_resolver(host: str) -> list[str]:
    return ["10.0.0.7"] if host.startswith("intern.") else [PUBLIC]


class FakeQueue:
    def __init__(self) -> None:
        self.jobs: list[dict[str, Any]] = []

    async def enqueue(
        self, name: str, *, org_id: Any, _job_id: str | None = None, **kwargs: Any
    ) -> None:
        job_arguments(name, org_id, kwargs)
        self.jobs.append({"name": name, "org_id": str(org_id), **kwargs})


@dataclass
class Receiver:
    """The organization's own system: answers with `status` and records each request."""

    status: int = 200
    requests: list[httpx.Request] = field(default_factory=list)

    def client(self) -> httpx.AsyncClient:
        def handle(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            return httpx.Response(self.status, text="ok" if self.status < 300 else "Internt fel")

        return httpx.AsyncClient(transport=httpx.MockTransport(handle))


@dataclass
class World:
    a: Org
    b: Org
    db: Database
    app: FastAPI
    admin: httpx.AsyncClient
    queue: FakeQueue
    owner: AppConnection
    app_conn: AppConnection


@pytest.fixture(autouse=True)
def _keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEYS", Fernet.generate_key().decode())
    get_settings.cache_clear()


@pytest.fixture
async def world(
    owner_conn: AppConnection,
    app_conn: AppConnection,
    test_database: HarnessDatabase,
    app: FastAPI,
    client: httpx.AsyncClient,
) -> AsyncIterator[World]:
    db = Database(test_database.app_url, max_size=4)
    await db.open()
    queue = FakeQueue()
    app.state.queue = queue
    app.state.webhook_resolver = public_resolver
    try:
        a = await _seeded(owner_conn, db, "Webhook A AB", "sales_b2b")
        b = await _seeded(owner_conn, db, "Webhook B AB", "sales_b2b")
        await as_user(app_conn, client, a.admin)
        yield World(a, b, db, app, client, queue, owner_conn, app_conn)
    finally:
        del app.state.webhook_resolver
        await db.close()


async def create_webhook(
    w: World, org: Org | None = None, **values: Any
) -> tuple[dict[str, Any], str]:
    org = org or w.a
    response = await w.admin.post(
        f"/api/o/{org.slug}/settings/webhooks",
        json={
            "name": "Ekonomisystemet",
            "url": URL,
            "event_types": ["company.created", "deal.updated", "deal.stage_changed"],
            "gdpr_confirmed": True,
            **values,
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    return body["endpoint"], body["secret"]


async def deliveries(w: World, org: Org) -> list[dict[str, Any]]:
    async with in_context(w.owner, org_id=org.id):
        cur = await w.owner.execute(
            "select * from webhook_deliveries where organization_id = %s"
            " order by created_at, event_type",
            (org.id,),
        )
        return [dict(row) for row in await cur.fetchall()]


async def dispatch(w: World, receiver: Receiver, at: Any = None) -> dict[str, int]:
    return await dispatcher.run_dispatch(
        w.db,
        keyring_from_settings(get_settings()),
        now=at,
        client=receiver.client,
        resolve=public_resolver,
    )


# --- settings -------------------------------------------------------------------------------


async def test_creating_needs_the_gdpr_confirmation_and_a_public_https_url(world: World) -> None:
    base = f"/api/o/{world.a.slug}/settings/webhooks"
    body = {"name": "X", "url": URL, "event_types": ["company.created"]}
    cases = [
        ({**body}, "gdpr_confirmed", "required"),
        ({**body, "gdpr_confirmed": True, "url": "http://hooks.example.com/"}, "url", "https_only"),
        (
            {**body, "gdpr_confirmed": True, "url": "https://intern.example.com/"},
            "url",
            "private_address",
        ),
        (
            {**body, "gdpr_confirmed": True, "url": "https://169.254.169.254/"},
            "url",
            "private_address",
        ),
        (
            {**body, "gdpr_confirmed": True, "event_types": ["company.exploded"]},
            "event_types",
            "unknown",
        ),
        ({**body, "gdpr_confirmed": True, "event_types": []}, "event_types", "required"),
    ]
    for json_body, field_name, reason in cases:
        response = await world.admin.post(base, json=json_body)
        assert response.status_code == 422, json_body
        error = response.json()["error"]
        assert (error["field"], error["reason"]) == (field_name, reason), json_body
    assert (await world.admin.get(base)).json()["endpoints"] == []


async def test_the_secret_is_shown_once_and_never_stored_in_clear_or_history(
    world: World,
) -> None:
    endpoint, secret = await create_webhook(world)
    assert secret.startswith("whsec_")
    listed = (await world.admin.get(f"/api/o/{world.a.slug}/settings/webhooks")).json()
    assert secret not in json.dumps(listed)
    assert "secret" not in listed["endpoints"][0]
    assert "deal.stage_changed" in listed["event_types"]

    async with in_context(world.owner, org_id=world.a.id):
        cur = await world.owner.execute(
            "select secret_enc, gdpr_confirmed_by_user_id from webhook_endpoints where id = %s",
            (endpoint["id"],),
        )
        row = await cur.fetchone()
        assert row is not None
        assert secret not in row["secret_enc"]
        assert row["gdpr_confirmed_by_user_id"] == world.a.admin
        cur = await world.owner.execute(
            "select field, new_value from record_events where entity_type = 'webhook_endpoint'"
            " and entity_id = %s",
            (endpoint["id"],),
        )
        history = await cur.fetchall()
        assert history and all(event["field"] != "secret_enc" for event in history)
        assert secret not in json.dumps([dict(e) for e in history], default=str)
        cur = await world.owner.execute(
            "select action, metadata from audit_log where organization_id = %s"
            " and action like 'webhook.%%'",
            (world.a.id,),
        )
        audits = await cur.fetchall()
    assert [a["action"] for a in audits] == ["webhook.created"]
    assert audits[0]["metadata"]["gdpr_confirmed"] is True


async def test_members_cannot_manage_webhooks(world: World) -> None:
    endpoint, _ = await create_webhook(world)
    await as_user(world.app_conn, world.admin, world.a.member)
    base = f"/api/o/{world.a.slug}/settings/webhooks"
    responses = [
        await world.admin.get(base),
        await world.admin.post(base, json={"name": "X", "url": URL, "event_types": ["ping"]}),
        await world.admin.patch(f"{base}/{endpoint['id']}", json={"is_active": False}),
        await world.admin.post(f"{base}/{endpoint['id']}/test"),
        await world.admin.get(f"{base}/{endpoint['id']}/deliveries"),
        await world.admin.delete(f"{base}/{endpoint['id']}"),
    ]
    assert [r.status_code for r in responses] == [403] * 6


# --- the outbox -----------------------------------------------------------------------------


async def test_a_change_and_its_event_commit_together(world: World) -> None:
    endpoint, _ = await create_webhook(world)
    response = await world.admin.post(
        f"/api/o/{world.a.slug}/companies", json={"name": "Älvdalens Bryggeri AB"}
    )
    assert response.status_code == 201, response.text
    company = response.json()["company"]

    [delivery] = await deliveries(world, world.a)
    assert delivery["endpoint_id"] == uuid.UUID(endpoint["id"])
    assert delivery["event_type"] == "company.created"
    assert delivery["status"] == "pending"
    payload = delivery["payload"]
    assert payload["type"] == "company.created"
    assert payload["id"] == f"evt_{delivery['event_id'].hex}"
    assert payload["organization_id"] == str(world.a.id)
    assert payload["actor"]["type"] == "user"
    assert payload["data"]["object"]["id"] == company["id"]
    assert payload["data"]["object"]["name"] == "Älvdalens Bryggeri AB"
    assert payload["data"]["changes"] == {}

    # A rolled-back change sends nothing.
    with pytest.raises(RuntimeError):
        async with system_tx(world.db, world.a.id) as conn:
            await conn.execute(
                "update companies set name = 'Rullas tillbaka AB' where id = %s",
                (company["id"],),
            )
            raise RuntimeError("rollback")
    assert len(await deliveries(world, world.a)) == 1

    # An event type the endpoint did not choose is not queued; neither are B's changes.
    response = await world.admin.post(
        f"/api/o/{world.a.slug}/people", json={"first_name": "Astrid", "last_name": "Exempel"}
    )
    assert response.status_code == 201, response.text
    await as_user(world.app_conn, world.admin, world.b.admin)
    response = await world.admin.post(f"/api/o/{world.b.slug}/companies", json={"name": "B AB"})
    assert response.status_code == 201, response.text
    assert len(await deliveries(world, world.a)) == 1
    assert await deliveries(world, world.b) == []


async def test_a_stage_move_sends_updated_and_stage_changed_with_before_and_after(
    world: World,
) -> None:
    await create_webhook(world)
    s = await stages(world.admin, world.a)
    response = await world.admin.post(f"/api/o/{world.a.slug}/deals", json={"name": "Sponsring"})
    assert response.status_code == 201, response.text
    deal = response.json()["deal"]
    assert await deliveries(world, world.a) == []  # deal.created was not chosen

    response = await move(world.admin, world.a, deal, s["demo_done"]["id"])
    assert response.status_code == 200, response.text
    sent = await deliveries(world, world.a)
    assert sorted(d["event_type"] for d in sent) == ["deal.stage_changed", "deal.updated"]
    # One event per type, each with its own id; the same changes in both.
    assert len({d["event_id"] for d in sent}) == 2
    for d in sent:
        changes = d["payload"]["data"]["changes"]
        assert changes["stage_id"] == {
            "before": deal["stage_id"],
            "after": s["demo_done"]["id"],
        }
        assert d["payload"]["data"]["object"]["stage"]["id"] == s["demo_done"]["id"]


async def test_inactive_and_deleted_endpoints_get_nothing(world: World) -> None:
    endpoint, _ = await create_webhook(world)
    base = f"/api/o/{world.a.slug}/settings/webhooks/{endpoint['id']}"
    response = await world.admin.patch(base, json={"is_active": False})
    assert response.status_code == 200, response.text
    assert response.json()["endpoint"]["disabled_reason"] == "manual"
    await world.admin.post(f"/api/o/{world.a.slug}/companies", json={"name": "Tyst AB"})
    assert await deliveries(world, world.a) == []

    assert (await world.admin.patch(base, json={"is_active": True})).status_code == 200
    assert (await world.admin.delete(base)).status_code == 204
    await world.admin.post(f"/api/o/{world.a.slug}/companies", json={"name": "Tyst 2 AB"})
    assert await deliveries(world, world.a) == []
    assert (await world.admin.get(base + "/deliveries")).status_code == 404

    # Disable, enable and delete are in the field history and the audit log.
    async with in_context(world.owner, org_id=world.a.id):
        cur = await world.owner.execute(
            "select action, field, new_value from record_events"
            " where entity_type = 'webhook_endpoint' and entity_id = %s order by occurred_at, id",
            (endpoint["id"],),
        )
        history = [(e["action"], e["field"]) for e in await cur.fetchall()]
        cur = await world.owner.execute(
            "select action from audit_log where organization_id = %s"
            " and action like 'webhook.%%' order by occurred_at, id",
            (world.a.id,),
        )
        audits = [a["action"] for a in await cur.fetchall()]
    assert ("updated", "is_active") in history
    assert ("updated", "disabled_reason") in history
    assert history[-1] == ("deleted", None)
    assert audits == ["webhook.created", "webhook.disabled", "webhook.enabled", "webhook.deleted"]


# --- the dispatcher -------------------------------------------------------------------------


async def test_a_delivery_is_signed_sent_to_the_checked_address_and_logged(world: World) -> None:
    endpoint, secret = await create_webhook(world)
    await world.admin.post(f"/api/o/{world.a.slug}/companies", json={"name": "Signerat AB"})
    receiver = Receiver()
    totals = await dispatch(world, receiver)
    assert totals["succeeded"] == 1

    [request] = receiver.requests
    assert str(request.url) == f"https://{PUBLIC}/crm"
    assert request.headers["host"] == "hooks.example.com"
    assert request.extensions["sni_hostname"] == "hooks.example.com"
    assert request.headers["x-algamo-event-type"] == "company.created"
    body = request.content
    assert signing.verify(
        request.headers["x-algamo-signature"], body, [secret], now=clock.now().timestamp()
    )
    payload = json.loads(body)
    assert request.headers["x-algamo-event-id"] == payload["id"]
    assert payload["data"]["object"]["name"] == "Signerat AB"

    log = (
        await world.admin.get(
            f"/api/o/{world.a.slug}/settings/webhooks/{endpoint['id']}/deliveries"
        )
    ).json()["deliveries"]
    assert [(d["status"], d["attempt"], d["response_status"]) for d in log] == [
        ("succeeded", 1, 200)
    ]
    assert log[0]["event_id"] == payload["id"]

    # Delivered once: the next run has nothing to do.
    assert (await dispatch(world, receiver))["organizations"] == 0
    assert len(receiver.requests) == 1


async def test_without_encryption_keys_a_new_webhook_is_503_not_a_crash(world: World) -> None:
    """No TOKEN_ENCRYPTION_KEYS (development, test): the secret cannot be sealed. 503 and
    nothing stored, never a 500."""
    settings = world.app.state.settings
    world.app.state.settings = settings.model_copy(update={"token_encryption_keys": None})
    try:
        url = f"/api/o/{world.a.slug}/settings/webhooks"
        response = await world.admin.post(
            url,
            json={
                "name": "Utan nycklar",
                "url": URL,
                "event_types": ["company.created"],
                "gdpr_confirmed": True,
            },
        )
        assert response.status_code == 503, response.text
        assert response.json()["error"]["code"] == "unavailable"
        assert (await world.admin.get(url)).json()["endpoints"] == []
    finally:
        world.app.state.settings = settings


async def test_the_dispatch_runs_without_keys_and_keeps_due_deliveries_queued(
    world: World,
) -> None:
    """The every-minute job without keys: nothing due is a quiet run, not a failure; a
    due delivery stays queued (unsigned, unsent) until the keys are back."""
    receiver = Receiver()
    # The test database is shared: other tests' organizations can be due too, so only
    # the outcome is exact, not how many organizations were looked at.
    quiet = await dispatcher.run_dispatch(world.db, None, client=receiver.client)
    assert (quiet["succeeded"], quiet["failed"], quiet["dead"]) == (0, 0, 0)
    assert receiver.requests == []
    await create_webhook(world)
    await world.admin.post(f"/api/o/{world.a.slug}/companies", json={"name": "Väntar AB"})
    waiting = await dispatcher.run_dispatch(
        world.db, None, client=receiver.client, resolve=public_resolver
    )
    assert waiting["organizations"] >= 1 and waiting["succeeded"] == 0
    assert receiver.requests == []
    assert [d["status"] for d in await deliveries(world, world.a)] == ["pending"]
    # With the keys back it goes out.
    assert (await dispatch(world, receiver))["succeeded"] == 1


async def test_failures_back_off_then_give_up_and_can_be_retried(world: World) -> None:
    await create_webhook(world)
    await world.admin.post(f"/api/o/{world.a.slug}/companies", json={"name": "Nere AB"})
    receiver = Receiver(status=500)
    at = clock.now()
    waits = []
    for _ in range(dispatcher.MAX_ATTEMPTS):
        await dispatch(world, receiver, at)
        [d] = await deliveries(world, world.a)
        if d["status"] == "dead":
            break
        waits.append(d["next_attempt_at"] - at)
        # Nothing is sent before it is due.
        await dispatch(world, receiver, d["next_attempt_at"] - timedelta(seconds=1))
        at = d["next_attempt_at"]
    assert waits == list(dispatcher.RETRY_AFTER)
    assert len(receiver.requests) == dispatcher.MAX_ATTEMPTS
    assert (d["status"], d["attempt"], d["response_status"]) == ("dead", 8, 500)
    assert d["response_snippet"] == "Internt fel"

    # "Försök igen": due now, attempts kept; a succeeded delivery cannot be retried.
    retry = f"/api/o/{world.a.slug}/settings/webhooks/deliveries/{d['id']}/retry"
    response = await world.admin.post(retry)
    assert response.status_code == 202, response.text
    assert response.json()["delivery"]["status"] == "pending"
    assert world.queue.jobs[-1]["name"] == "dispatch_webhooks_for_org"
    receiver.status = 204
    await dispatch(world, receiver)
    [d] = await deliveries(world, world.a)
    assert (d["status"], d["attempt"]) == ("succeeded", 9)
    assert (await world.admin.post(retry)).status_code == 409


# --- a receiver gets bounded resources (security review 2026-12-12) ------------------------


def answering(handler: Any) -> Any:
    """A Receiver-like client factory around an async MockTransport handler."""
    return lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_a_receiver_that_never_finishes_is_a_timed_out_failed_attempt(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(dispatcher, "DELIVERY_DEADLINE_SECONDS", 0.2)
    await create_webhook(world)
    await world.admin.post(f"/api/o/{world.a.slug}/companies", json={"name": "Långsam AB"})

    async def drip(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(5)
        return httpx.Response(200)

    totals = await dispatcher.run_dispatch(
        world.db,
        keyring_from_settings(get_settings()),
        client=answering(drip),
        resolve=public_resolver,
    )

    assert totals["failed"] == 1
    [d] = await deliveries(world, world.a)
    assert (d["status"], d["attempt"], d["response_snippet"]) == ("failed", 1, "Timeout")
    async with in_context(world.owner, org_id=world.a.id):
        cur = await world.owner.execute(
            "select consecutive_failures from webhook_endpoints where organization_id = %s",
            (world.a.id,),
        )
        assert await cur.fetchone() == {"consecutive_failures": 1}


async def test_only_the_start_of_a_huge_answer_is_read(world: World) -> None:
    await create_webhook(world)
    await world.admin.post(f"/api/o/{world.a.slug}/companies", json={"name": "Stort svar AB"})
    sent: list[int] = []

    async def endless() -> AsyncIterator[bytes]:
        for _ in range(100_000):
            sent.append(1)
            yield b"x" * 1024

    async def huge(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=endless())

    totals = await dispatcher.run_dispatch(
        world.db,
        keyring_from_settings(get_settings()),
        client=answering(huge),
        resolve=public_resolver,
    )

    assert totals["succeeded"] == 1
    [d] = await deliveries(world, world.a)
    assert d["response_snippet"] == "x" * dispatcher.SNIPPET
    # A couple of kilobytes, not the 100 MB on offer.
    assert len(sent) <= 3


async def test_an_organization_out_of_time_hands_its_deliveries_back(world: World) -> None:
    await create_webhook(world)
    await world.admin.post(f"/api/o/{world.a.slug}/companies", json={"name": "Väntar AB"})
    receiver = Receiver()
    at = clock.now()

    counts = await dispatcher.dispatch_org(
        world.db,
        world.a.id,
        keyring_from_settings(get_settings()),
        now=at,
        client=receiver.client,
        resolve=public_resolver,
        deadline=time.monotonic() - 1,
    )

    assert counts == {"succeeded": 0, "failed": 0, "dead": 0, "dropped": 0}
    assert receiver.requests == []
    [d] = await deliveries(world, world.a)
    # Due again at once, not after the 5-minute lease.
    assert (d["status"], d["attempt"]) == ("pending", 0) and d["next_attempt_at"] <= at
    assert (await dispatch(world, receiver))["succeeded"] == 1


def test_the_client_ignores_the_environment_and_reuses_no_connection() -> None:
    client = dispatcher.default_client()
    assert client.trust_env is False
    assert client.follow_redirects is False


async def test_test_and_retry_clicks_queue_one_dispatch_a_minute(world: World) -> None:
    endpoint, _ = await create_webhook(world)
    ids: list[str | None] = []
    original = world.queue.enqueue

    async def recording(name: str, *, org_id: Any, _job_id: str | None = None, **kw: Any) -> None:
        ids.append(_job_id)
        await original(name, org_id=org_id, _job_id=_job_id, **kw)

    world.queue.enqueue = recording  # type: ignore[method-assign]
    for _ in range(2):
        response = await world.admin.post(
            f"/api/o/{world.a.slug}/settings/webhooks/{endpoint['id']}/test"
        )
        assert response.status_code == 202
    assert len(set(ids)) == 1 and ids[0] is not None
    assert ids[0].startswith(f"dispatch_webhooks_for_org:{world.a.id}:")


async def test_twenty_failures_in_a_row_turn_the_endpoint_off_and_tell_the_admins(
    world: World,
) -> None:
    endpoint, _ = await create_webhook(world, event_types=["company.created"])
    for _ in range(dispatcher.AUTO_DISABLE_AFTER):
        # Unlike names: similar ones would be held as possible duplicates.
        name = f"Bolag {uuid.uuid4().hex[:10]}"
        response = await world.admin.post(f"/api/o/{world.a.slug}/companies", json={"name": name})
        assert response.status_code == 201, response.text
    receiver = Receiver(status=503)
    await dispatch(world, receiver)
    assert len(receiver.requests) == dispatcher.AUTO_DISABLE_AFTER

    [listed] = (await world.admin.get(f"/api/o/{world.a.slug}/settings/webhooks")).json()[
        "endpoints"
    ]
    assert listed["is_active"] is False
    assert listed["disabled_reason"] == "consecutive_failures"
    async with in_context(world.owner, org_id=world.a.id):
        cur = await world.owner.execute(
            "select recipient_user_id, type, link_path, entity_type from notifications"
            " where organization_id = %s and type = 'webhook_disabled'",
            (world.a.id,),
        )
        notices = await cur.fetchall()
        cur = await world.owner.execute(
            "select actor_type, metadata from audit_log where organization_id = %s"
            " and action = 'webhook.auto_disabled'",
            (world.a.id,),
        )
        [audit] = await cur.fetchall()
    assert {n["recipient_user_id"] for n in notices} == {world.a.owner, world.a.admin}
    assert {(n["link_path"], n["entity_type"]) for n in notices} == {
        ("/settings/webhooks", "webhook_endpoint")
    }
    assert audit["actor_type"] == "system"
    assert audit["metadata"]["consecutive_failures"] == dispatcher.AUTO_DISABLE_AFTER

    # Turned off: due retries are dropped, not sent. Turned on again: the count restarts.
    future = clock.now() + timedelta(days=2)
    await dispatch(world, receiver, future)
    assert len(receiver.requests) == dispatcher.AUTO_DISABLE_AFTER
    base = f"/api/o/{world.a.slug}/settings/webhooks/{endpoint['id']}"
    response = await world.admin.patch(base, json={"is_active": True})
    assert response.json()["endpoint"]["consecutive_failures"] == 0


async def test_a_test_ping_is_sent_also_to_an_inactive_endpoint(world: World) -> None:
    endpoint, _ = await create_webhook(world)
    base = f"/api/o/{world.a.slug}/settings/webhooks/{endpoint['id']}"
    await world.admin.patch(base, json={"is_active": False})
    response = await world.admin.post(base + "/test")
    assert response.status_code == 202, response.text
    receiver = Receiver()
    await dispatch(world, receiver)
    [request] = receiver.requests
    assert request.headers["x-algamo-event-type"] == "ping"
    assert json.loads(request.content)["data"] == {"object": None, "changes": {}}


async def test_a_url_that_now_resolves_privately_is_not_posted(world: World) -> None:
    """DNS can change after the URL was saved: the check runs again at every delivery."""
    await create_webhook(world)
    await world.admin.post(f"/api/o/{world.a.slug}/companies", json={"name": "Ombytt AB"})

    async def rebound(host: str) -> list[str]:
        return ["127.0.0.1"]

    receiver = Receiver()
    await dispatcher.run_dispatch(
        world.db,
        keyring_from_settings(get_settings()),
        client=receiver.client,
        resolve=rebound,
    )
    assert receiver.requests == []
    [d] = await deliveries(world, world.a)
    assert (d["status"], d["response_snippet"]) == ("failed", "blocked: private_address")


# --- retention and GDPR ---------------------------------------------------------------------


async def test_payloads_are_cleared_after_30_days_and_on_erasure(world: World) -> None:
    await create_webhook(world, event_types=["company.created", "person.created"])
    await world.admin.post(f"/api/o/{world.a.slug}/companies", json={"name": "Gammal AB"})
    response = await world.admin.post(
        f"/api/o/{world.a.slug}/people", json={"first_name": "Greta", "last_name": "Exempel"}
    )
    person = response.json()["person"]
    old, new = await deliveries(world, world.a)
    async with in_context(world.owner, org_id=world.a.id):
        await world.owner.execute(
            "update webhook_deliveries set created_at = now() - interval '31 days' where id = %s",
            (old["id"],),
        )
    result = await run_purge(world.db)
    assert result == {"organizations": 1, "purged": 1}
    after = {d["id"]: d for d in await deliveries(world, world.a)}
    assert after[old["id"]]["payload"] is None
    assert after[old["id"]]["status"] == "pending"  # the log row stays
    assert after[new["id"]]["payload"] is not None

    async with system_tx(world.db, world.a.id) as conn:
        assert await erase_webhook_data_for_person(conn, world.a.id, uuid.UUID(person["id"])) == 1
    assert all(d["payload"] is None for d in await deliveries(world, world.a))

    # A cleared delivery is dropped rather than sent empty.
    receiver = Receiver()
    await dispatch(world, receiver)
    assert receiver.requests == []


async def test_the_dispatch_job_only_touches_its_own_organization(world: World) -> None:
    await create_webhook(world, event_types=["company.created"])
    await as_user(world.app_conn, world.admin, world.b.admin)
    await create_webhook(world, world.b, event_types=["company.created"])
    await world.admin.post(f"/api/o/{world.b.slug}/companies", json={"name": "Bara B AB"})
    await as_user(world.app_conn, world.admin, world.a.admin)
    await world.admin.post(f"/api/o/{world.a.slug}/companies", json={"name": "Bara A AB"})

    receiver = Receiver()
    counts = await dispatcher.dispatch_org(
        world.db,
        world.a.id,
        keyring_from_settings(get_settings()),
        client=receiver.client,
        resolve=public_resolver,
    )
    assert counts["succeeded"] == 1
    assert [json.loads(r.content)["data"]["object"]["name"] for r in receiver.requests] == [
        "Bara A AB"
    ]
    [b_delivery] = await deliveries(world, world.b)
    assert b_delivery["status"] == "pending"
