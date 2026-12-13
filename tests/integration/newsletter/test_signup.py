"""Website newsletter signups (#143), against a real Postgres with the fake ESP: the
public endpoint's checks and its one answer, the double opt-in through the ESP and its
confirmation webhook, suppressed addresses, idempotency, the settings API and secret
rotation, isolation between organizations, and the expiry and purge of unconfirmed
signups. Fictional data (R2)."""

import json
import uuid
from datetime import timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from crm.core import clock
from crm.core.config import get_settings
from crm.core.db import Database
from crm.esp.base import EspUnavailable
from crm.gdpr.email_hash import email_hash
from crm.inbound import signature
from crm.newsletter import consent, signup
from crm.newsletter.signup_endpoints import DEFAULT_CONSENT_TEXT
from crm.security.keyring import keyring_from_settings
from integration.tenancy import in_context

from .conftest import Esp, Side, World, address, connect
from .test_eligibility import subscribe
from .test_esp_webhooks import deliver, drain, event, register

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("esp_keys")]

TEMPLATE = "7"
NAME = "Nyhetsbrev \N{EN DASH} exempel.se"
THANKS = "https://www.example.com/nyhetsbrev/tack"


def url(side: Side, path: str = "") -> str:
    return f"/api/o/{side.slug}/settings/newsletter/signup-endpoints{path}"


async def endpoint(
    world: World, client: httpx.AsyncClient, side: Side, **body: Any
) -> tuple[dict[str, Any], str]:
    """A new signup endpoint, created by the side's admin: (endpoint, secret)."""
    await world.sign_in(client, side.admin)
    response = await client.post(
        url(side),
        json={
            "name": NAME,
            "doi_template_ref": TEMPLATE,
            "redirect_url": THANKS,
            **body,
        },
    )
    assert response.status_code == 201, response.text
    data = response.json()
    return data["endpoint"], data["secret"]


def payload(email: str, **fields: Any) -> dict[str, Any]:
    return {
        "submission_id": f"nl-{uuid.uuid4().hex[:12]}",
        "email": email,
        "first_name": "Anna",
        "last_name": "Exempel",
        "consent_given": True,
        "consent_text_version": 1,
        "form_url": "https://www.example.com/nyhetsbrev",
        "client_ip": "203.0.113.7",
        "user_agent": "Mozilla/5.0 (exempel)",
        "honeypot": "",
        **fields,
    }


async def post(
    client: httpx.AsyncClient,
    endpoint_id: Any,
    secret: str,
    body: Any,
    *,
    at: int | None = None,
) -> httpx.Response:
    """What the website's server does: sign the exact bytes and post them."""
    client.cookies.clear()
    raw = json.dumps(body).encode()
    stamp = at if at is not None else int(clock.now().timestamp())
    return await client.post(
        f"/api/public/newsletter/signup/{endpoint_id}",
        content=raw,
        headers={
            "Content-Type": "application/json",
            signature.HEADER: signature.header_value(secret, stamp, raw),
        },
    )


async def process(db: Database, esp: Esp, app: FastAPI) -> list[str | None]:
    """Run the queued `newsletter_signup_process` jobs, as the worker would."""
    settings = get_settings()
    keyring = keyring_from_settings(settings)
    results = []
    jobs, app.state.queue.jobs = app.state.queue.jobs, []
    for job in jobs:
        if job["job"] == signup.JOB:
            results.append(
                await signup.process_signup(
                    db,
                    settings,
                    keyring,
                    esp.factory,
                    uuid.UUID(job["org_id"]),
                    uuid.UUID(job["signup_id"]),
                )
            )
    return results


async def signups(world: World, side: Side) -> list[dict[str, Any]]:
    return await world.rows(
        side,
        "select * from newsletter_signups where organization_id = %s order by received_at, id",
        (side.id,),
    )


async def consents(world: World, side: Side, email: str) -> list[dict[str, Any]]:
    return await world.rows(
        side,
        "select * from marketing_consents where organization_id = %s and email_hash = %s"
        " order by created_at",
        (side.id, email_hash(world.settings, side.id, email)),
    )


async def people_with(world: World, side: Side, email: str) -> list[dict[str, Any]]:
    return await world.rows(
        side,
        "select p.* from people p join person_emails e on e.person_id = p.id"
        " and e.organization_id = p.organization_id where p.organization_id = %s"
        " and e.email = %s",
        (side.id, email),
    )


async def suppress(world: World, side: Side, email: str) -> None:
    """An earlier opt-out of the address (a manual "Avregistrera")."""
    hashed = email_hash(world.settings, side.id, email)
    await world.run(
        side,
        lambda conn: consent.withdraw(
            conn, side.id, hashed, source="crm_manual", actor_user_id=None
        ),
    )


async def ready(
    world: World, client: httpx.AsyncClient, side: Side, esp: Esp
) -> tuple[dict[str, Any], str]:
    await connect(world, client, side)
    return await endpoint(world, client, side)


# --- the happy path ------------------------------------------------------------------------


async def test_a_signup_starts_one_double_opt_in_and_only_the_confirmation_subscribes(
    world: World, client: httpx.AsyncClient, esp: Esp, db: Database, app: FastAPI
) -> None:
    a = world.a
    conn_id, token = await register(world, client, a, esp)
    created, secret = await endpoint(world, client, a)
    email = address("anna")

    response = await post(client, created["id"], secret, payload(email))
    assert response.status_code == 202 and response.json() == {"status": "received"}
    # The job gets ids only; the row holds the address encrypted until it is processed.
    (job,) = app.state.queue.jobs
    assert set(job) == {"job", "_job_id", "org_id", "signup_id"}
    (row,) = await signups(world, a)
    assert row["status"] == "received" and row["payload_enc"] and email not in row["payload_enc"]

    assert await process(db, esp, app) == ["doi_started"]
    fake = esp.of()
    (doi,) = fake.double_opt_ins
    assert doi["email"] == email and doi["template_ref"] == TEMPLATE
    assert doi["redirect_url"] == THANKS
    assert doi["attributes"] == {"first_name": "Anna", "last_name": "Exempel"}
    # The CRM itself sends nothing: the only ESP calls are the sync's and this one.
    assert not [c for c in fake.calls if "send" in c[0] or "campaign" in c[0]]

    (pending,) = await consents(world, a, email)
    assert pending["status"] == "pending" and pending["basis"] == "double_opt_in"
    assert pending["consent_text"] == DEFAULT_CONSENT_TEXT
    assert pending["consent_text_version"] == "1" and pending["source"] == "website_form"
    assert pending["source_detail"] == NAME
    assert pending["requested_at"] is not None
    assert str(pending["ip_address"]) == "203.0.113.7"
    assert pending["user_agent"] == "Mozilla/5.0 (exempel)"

    (person,) = await people_with(world, a, email)
    assert person["data_source"] == "web_form"
    assert person["data_source_detail"] == NAME
    assert person["legal_basis"] == "consent" and person["company_id"] is None
    assert person["id"] not in await world.audience(a)
    deals = await world.rows(
        a,
        "select id from deals where organization_id = %s and primary_contact_id = %s",
        (a.id, person["id"]),
    )
    assert deals == []
    created_events = await world.rows(
        a,
        "select actor_type, source from record_events where organization_id = %s"
        " and entity_type = 'person' and entity_id = %s and action = 'created'",
        (a.id, person["id"]),
    )
    assert created_events == [{"actor_type": "system", "source": "newsletter_signup"}]
    (row,) = await signups(world, a)
    assert row["status"] == "doi_started" and row["payload_enc"] is None
    assert row["person_id"] == person["id"] and row["created_person"]
    assert row["consent_id"] == pending["id"]

    # The person clicks the link; the ESP's webhook confirms (#142).
    fake.confirm_double_opt_in(email)
    later = clock.now() + timedelta(seconds=5)
    await deliver(client, conn_id, token, event("list_addition", email, later))
    assert [o.result for o in await drain(world, db, esp, app)] == ["applied"]
    (confirmed,) = await consents(world, a, email)
    assert confirmed["status"] == "confirmed"
    assert person["id"] in await world.audience(a)
    assert (await signups(world, a))[0]["status"] == "confirmed"


async def test_without_store_consent_ip_the_ip_and_user_agent_are_dropped(
    world: World, client: httpx.AsyncClient, esp: Esp, db: Database, app: FastAPI
) -> None:
    a = world.a
    created, secret = await ready(world, client, a, esp)
    saved = await client.put(
        f"/api/o/{a.slug}/settings/newsletter/general", json={"store_consent_ip": False}
    )
    assert saved.status_code == 200, saved.text
    email = address("utan-ip")

    await post(client, created["id"], secret, payload(email))
    await process(db, esp, app)

    (row,) = await consents(world, a, email)
    assert row["ip_address"] is None and row["user_agent"] is None


async def test_an_existing_contact_gets_only_the_consent(
    world: World, client: httpx.AsyncClient, esp: Esp, db: Database, app: FastAPI
) -> None:
    a = world.a
    created, secret = await ready(world, client, a, esp)
    email = address("befintlig")
    person = await world.person(a, "annan." + email)
    async with in_context(world.owner, org_id=a.id, user_id=a.member):
        await world.owner.execute(
            "insert into person_emails (organization_id, person_id, email, is_primary)"
            " values (%s, %s, %s, false)",
            (a.id, person, email),
        )
    before = (await world.rows(a, "select * from people where id = %s", (person,)))[0]

    await post(client, created["id"], secret, payload(email.upper(), first_name="Ändrat"))
    assert await process(db, esp, app) == ["doi_started"]

    after = (await world.rows(a, "select * from people where id = %s", (person,)))[0]
    assert after == before
    (row,) = await consents(world, a, email)
    assert row["person_id"] == person and row["status"] == "pending"
    assert not (await signups(world, a))[0]["created_person"]


# --- one answer for everything ------------------------------------------------------------


async def test_the_answer_is_the_same_for_new_known_subscribed_suppressed_and_invalid(
    world: World, client: httpx.AsyncClient, esp: Esp, db: Database, app: FastAPI
) -> None:
    a = world.a
    created, secret = await ready(world, client, a, esp)
    new, known, subscribed, suppressed = (
        address(name) for name in ("ny", "kand", "prenumerant", "sparrad")
    )
    await world.person(a, known)
    await subscribe(world, a, await world.person(a, subscribed), subscribed)
    await suppress(world, a, suppressed)

    answers = [
        await post(client, created["id"], secret, payload(email))
        for email in (new, known, subscribed, suppressed, "inte-en-adress")
    ]
    answers.append(await post(client, created["id"], secret, payload(new, honeypot="bot")))

    assert {(r.status_code, r.content) for r in answers} == {(202, b'{"status":"received"}')}
    results = await process(db, esp, app)
    assert sorted(r or "" for r in results) == [
        "confirmed",
        "doi_started",
        "doi_started",
        "doi_started",
    ]
    # A subscriber gets no new email; the suppressed address does (its own request).
    assert sorted(d["email"] for d in esp.of().double_opt_ins) == sorted([new, known, suppressed])
    rows = await signups(world, a)
    assert sorted((r["status"], r["error"]) for r in rows) == sorted(
        [
            ("doi_started", None),
            ("doi_started", None),
            ("confirmed", None),
            ("doi_started", None),
            ("rejected", "invalid_email"),
            ("rejected", "honeypot"),
        ]
    )


async def test_a_suppressed_address_stays_suppressed_until_it_confirms(
    world: World, client: httpx.AsyncClient, esp: Esp, db: Database, app: FastAPI
) -> None:
    a = world.a
    conn_id, token = await register(world, client, a, esp)
    created, secret = await endpoint(world, client, a)
    email = address("ater")
    await suppress(world, a, email)

    async def open_suppressions() -> list[dict[str, Any]]:
        return await world.rows(
            a,
            "select * from marketing_suppressions where organization_id = %s and email_hash = %s",
            (a.id, email_hash(world.settings, a.id, email)),
        )

    await post(client, created["id"], secret, payload(email))
    await process(db, esp, app)
    (row,) = await open_suppressions()
    assert row["lifted_at"] is None

    esp.of().confirm_double_opt_in(email)
    later = clock.now() + timedelta(seconds=5)
    await deliver(client, conn_id, token, event("list_addition", email, later))
    await drain(world, db, esp, app)
    (row,) = await open_suppressions()
    assert row["lifted_at"] is not None and row["lifted_by_consent_id"] is not None


async def test_the_same_submission_twice_is_one_consent_and_one_email(
    world: World, client: httpx.AsyncClient, esp: Esp, db: Database, app: FastAPI
) -> None:
    a = world.a
    created, secret = await ready(world, client, a, esp)
    email = address("tva")
    body = payload(email)

    first = await post(client, created["id"], secret, body)
    second = await post(client, created["id"], secret, body)
    assert first.status_code == second.status_code == 202 and first.text == second.text
    assert await process(db, esp, app) == ["doi_started"]
    assert len(await consents(world, a, email)) == 1
    assert len(esp.of().double_opt_ins) == 1
    assert len(await signups(world, a)) == 1


async def test_a_sixth_signup_within_the_hour_is_answered_alike_and_goes_nowhere(
    world: World, client: httpx.AsyncClient, esp: Esp, db: Database, app: FastAPI
) -> None:
    a = world.a
    created, secret = await ready(world, client, a, esp)
    email = address("ivrig")
    answers = [await post(client, created["id"], secret, payload(email)) for _ in range(6)]
    assert {r.status_code for r in answers} == {202}
    assert [r["error"] for r in await signups(world, a)].count("rate_limited") == 1


# --- refusals ------------------------------------------------------------------------------


async def test_bad_signatures_and_payloads_are_refused_and_call_no_esp(
    world: World, client: httpx.AsyncClient, esp: Esp, db: Database, app: FastAPI
) -> None:
    a = world.a
    created, secret = await ready(world, client, a, esp)
    email = address("nej")
    stale = int((clock.now() - timedelta(minutes=6)).timestamp())
    no_consent = payload(email)
    del no_consent["consent_given"]

    statuses = [
        (await post(client, created["id"], "fiktiv-fel-hemlighet", payload(email))).status_code,
        (await post(client, created["id"], secret, payload(email), at=stale)).status_code,
        (await post(client, created["id"], secret, no_consent)).status_code,
        (
            await post(client, created["id"], secret, payload(email, consent_given=False))
        ).status_code,
        (
            await post(client, created["id"], secret, payload(email, consent_given="true"))
        ).status_code,
        (
            await post(client, created["id"], secret, payload(email, consent_text_version=2))
        ).status_code,
        (await post(client, uuid.uuid4(), secret, payload(email))).status_code,
    ]
    unsigned = await client.post(
        f"/api/public/newsletter/signup/{created['id']}", json=payload(email)
    )
    too_big = await post(client, created["id"], secret, payload(email, company="x" * 9000))

    assert statuses == [401, 401, 422, 422, 422, 422, 404]
    assert unsigned.status_code == 401 and too_big.status_code == 413
    refused = await post(client, created["id"], secret, payload(email, consent_given=False))
    assert refused.json()["error"]["fields"] == ["consent_given"]
    assert email not in refused.text
    assert await signups(world, a) == [] and app.state.queue.jobs == []
    assert esp.of().double_opt_ins == []

    # Inactive: 404 like an unknown id.
    await world.sign_in(client, a.admin)
    off = await client.patch(url(a, f"/{created['id']}"), json={"is_active": False})
    assert off.status_code == 200, off.text
    assert (await post(client, created["id"], secret, payload(email))).status_code == 404
    assert await signups(world, a) == []


async def test_the_previous_consent_text_version_keeps_working_with_its_own_text(
    world: World, client: httpx.AsyncClient, esp: Esp, db: Database, app: FastAPI
) -> None:
    a = world.a
    created, secret = await ready(world, client, a, esp)
    changed = await client.patch(
        url(a, f"/{created['id']}"), json={"consent_text": "Ja, skicka nyhetsbrevet."}
    )
    assert changed.json()["endpoint"]["consent_text_version"] == 2
    old, new = address("gammal"), address("ny")

    assert (await post(client, created["id"], secret, payload(old))).status_code == 202
    fresh = payload(new, consent_text_version=2)
    assert (await post(client, created["id"], secret, fresh)).status_code == 202
    await process(db, esp, app)

    assert (await consents(world, a, old))[0]["consent_text"] == DEFAULT_CONSENT_TEXT
    (row,) = await consents(world, a, new)
    assert row["consent_text"] == "Ja, skicka nyhetsbrevet."
    assert row["consent_text_version"] == "2"


async def test_an_esp_that_is_down_is_retried_and_fails_on_the_last_attempt(
    world: World, client: httpx.AsyncClient, esp: Esp, db: Database, app: FastAPI
) -> None:
    a = world.a
    created, secret = await ready(world, client, a, esp)
    email = address("nere")
    await post(client, created["id"], secret, payload(email))
    (job,) = app.state.queue.jobs
    org_id, signup_id = uuid.UUID(job["org_id"]), uuid.UUID(job["signup_id"])
    settings = get_settings()
    keyring = keyring_from_settings(settings)
    fake = esp.of()

    fake.fail_with = EspUnavailable("start_double_opt_in", 503, "http_503")
    with pytest.raises(EspUnavailable):
        await signup.process_signup(
            db, settings, keyring, esp.factory, org_id, signup_id, final_attempt=False
        )
    # The retry reuses the consent the first attempt recorded.
    assert (
        await signup.process_signup(
            db, settings, keyring, esp.factory, org_id, signup_id, final_attempt=False
        )
        == "doi_started"
    )
    assert len(await consents(world, a, email)) == 1
    assert (await signups(world, a))[0]["created_person"]

    other = address("nere-igen")
    await post(client, created["id"], secret, payload(other))
    app.state.queue.jobs = []
    (row,) = [r for r in await signups(world, a) if r["status"] == "received"]
    fake.fail_with = EspUnavailable("start_double_opt_in", 503, "http_503")
    assert (
        await signup.process_signup(
            db, settings, keyring, esp.factory, org_id, row["id"], final_attempt=True
        )
        == "failed"
    )
    failed = next(r for r in await signups(world, a) if r["id"] == row["id"])
    assert failed["error"] == "esp:unavailable" and failed["payload_enc"] is None


async def test_a_signup_whose_job_never_ran_is_processed_by_the_hourly_job(
    world: World, client: httpx.AsyncClient, esp: Esp, db: Database, app: FastAPI
) -> None:
    a = world.a
    created, secret = await ready(world, client, a, esp)
    email = address("glomd")
    await post(client, created["id"], secret, payload(email))
    app.state.queue.jobs = []  # the queue was down
    settings = get_settings()
    keyring = keyring_from_settings(settings)

    assert await signup.process_stuck(db, settings, keyring, esp.factory, a.id) == 0
    with clock.freeze(clock.now() + timedelta(hours=2)):
        assert await signup.process_stuck(db, settings, keyring, esp.factory, a.id) == 1
    assert [d["email"] for d in esp.of().double_opt_ins] == [email]


# --- isolation -----------------------------------------------------------------------------


async def test_one_organizations_secret_never_posts_to_another_and_people_stay_apart(
    world: World, client: httpx.AsyncClient, esp: Esp, db: Database, app: FastAPI
) -> None:
    a, b = world.a, world.b
    a_endpoint, a_secret = await ready(world, client, a, esp)
    await connect(world, client, b, "fiktiv-brevo-nyckel-b999")
    b_endpoint, _ = await endpoint(world, client, b)
    email = address("delad")
    b_person = await world.person(b, email)

    assert (await post(client, b_endpoint["id"], a_secret, payload(email))).status_code == 401
    assert (await post(client, a_endpoint["id"], a_secret, payload(email))).status_code == 202
    await process(db, esp, app)

    (a_person,) = await people_with(world, a, email)
    assert a_person["id"] != b_person
    assert await consents(world, b, email) == [] and await signups(world, b) == []
    (b_row,) = await people_with(world, b, email)
    assert b_row["legal_basis"] == "legitimate_interest"
    assert esp.of("fiktiv-brevo-nyckel-b999").double_opt_ins == []


# --- settings ------------------------------------------------------------------------------


async def test_settings_are_for_admins_and_the_secret_is_shown_only_once(
    world: World, client: httpx.AsyncClient, esp: Esp
) -> None:
    a = world.a
    created, secret = await endpoint(world, client, a)
    assert created["consent_text"] == DEFAULT_CONSENT_TEXT
    assert created["url"].endswith(f"/api/public/newsletter/signup/{created['id']}")

    listed = await client.get(url(a))
    assert listed.status_code == 200 and secret not in listed.text
    assert [e["id"] for e in listed.json()["endpoints"]] == [created["id"]]
    log = await client.get(url(a, f"/{created['id']}/signups"))
    assert log.status_code == 200 and log.json() == {"signups": []}

    bad = await client.patch(url(a, f"/{created['id']}"), json={"redirect_url": "http://x.se"})
    assert bad.status_code == 422
    assert bad.json()["error"]["reason"] == "https_required"
    renamed = await client.patch(url(a, f"/{created['id']}"), json={"name": "Nytt namn"})
    assert renamed.status_code == 200 and secret not in renamed.text

    await world.sign_in(client, a.member)
    assert (await client.get(url(a))).status_code == 403
    assert (await client.post(url(a), json={"name": "x"})).status_code == 403
    assert (await client.get(url(a, f"/{created['id']}/signups"))).status_code == 403
    rotate = await client.post(url(a, f"/{created['id']}/rotate-secret"))
    assert rotate.status_code == 403

    history = await world.rows(
        a,
        "select field, source from record_events where organization_id = %s"
        " and entity_type = 'newsletter_signup_endpoint' and entity_id = %s"
        " and action = 'updated'",
        (a.id, uuid.UUID(created["id"])),
    )
    assert {row["field"] for row in history} == {"name"}
    actions = await world.rows(
        a,
        "select action, metadata from audit_log where organization_id = %s"
        " and action like 'newsletter.signup%%' order by occurred_at",
        (a.id,),
    )
    assert [r["action"] for r in actions] == [
        "newsletter.signup_endpoint_created",
        "newsletter.signup_endpoint_updated",
    ]
    assert secret not in json.dumps([r["metadata"] for r in actions])
    stored = await world.rows(a, "select * from newsletter_signup_endpoints", ())
    assert secret not in json.dumps(stored, default=str)


async def test_after_rotation_both_secrets_work_for_24_hours_then_only_the_new_one(
    world: World, client: httpx.AsyncClient, esp: Esp, db: Database, app: FastAPI
) -> None:
    a = world.a
    created, old = await ready(world, client, a, esp)
    rotated = await client.post(url(a, f"/{created['id']}/rotate-secret"))
    assert rotated.status_code == 200, rotated.text
    new = rotated.json()["secret"]
    assert new != old and rotated.json()["endpoint"]["previous_secret_valid_until"]
    listed = await client.get(url(a))
    assert old not in listed.text and new not in listed.text

    assert (await post(client, created["id"], old, payload(address("g")))).status_code == 202
    assert (await post(client, created["id"], new, payload(address("n")))).status_code == 202
    with clock.freeze(clock.now() + timedelta(hours=24, minutes=1)):
        assert (await post(client, created["id"], old, payload(address("g")))).status_code == 401
        assert (await post(client, created["id"], new, payload(address("n")))).status_code == 202


async def test_the_signup_log_names_the_contact_but_never_the_address(
    world: World, client: httpx.AsyncClient, esp: Esp, db: Database, app: FastAPI
) -> None:
    a = world.a
    created, secret = await ready(world, client, a, esp)
    email = address("logg")
    await post(client, created["id"], secret, payload(email))
    await process(db, esp, app)

    await world.sign_in(client, a.admin)
    log = await client.get(url(a, f"/{created['id']}/signups"))
    (entry,) = log.json()["signups"]
    assert entry["status"] == "doi_started" and entry["person_name"] == "Anna Exempel"
    assert email not in log.text


# --- expiry and the purge ------------------------------------------------------------------


async def test_an_unconfirmed_signup_expires_and_its_new_contact_is_purged_after_30_days(
    world: World, client: httpx.AsyncClient, esp: Esp, db: Database, app: FastAPI
) -> None:
    a = world.a
    created, secret = await ready(world, client, a, esp)
    lone, known, worked = address("ensam"), address("kand"), address("bearbetad")
    existing = await world.person(a, known)
    for email in (lone, known, worked):
        await post(client, created["id"], secret, payload(email))
    await process(db, esp, app)
    (worked_person,) = await people_with(world, a, worked)
    # A member works with one of the new contacts: it is no longer the signup's alone.
    async with in_context(world.owner, org_id=a.id, user_id=a.member):
        await world.owner.execute(
            "update people set job_title = 'Ekonomichef' where id = %s", (worked_person["id"],)
        )
    lone_person = (await people_with(world, a, lone))[0]["id"]

    week = await signup.expire_and_purge(db, world.settings, a.id, clock.now() + timedelta(days=8))
    assert week == {"expired": 3, "purged": 0}
    assert {c["status"] for e in (lone, known, worked) for c in await consents(world, a, e)} == {
        "expired"
    }
    assert {r["status"] for r in await signups(world, a)} == {"expired"}

    month = clock.now() + timedelta(days=31)
    assert await signup.expire_and_purge(db, world.settings, a.id, month) == {
        "expired": 0,
        "purged": 1,
    }
    assert await world.rows(a, "select id from people where id = %s", (lone_person,)) == []
    assert await people_with(world, a, known) and await people_with(world, a, worked)
    assert existing in [p["id"] for p in await people_with(world, a, known)]
    erasures = await world.rows(
        a,
        "select action, metadata from audit_log where organization_id = %s"
        " and action in ('gdpr.erasure', 'newsletter.unconfirmed_signup_purged')",
        (a.id,),
    )
    assert sorted(r["action"] for r in erasures) == [
        "gdpr.erasure",
        "newsletter.unconfirmed_signup_purged",
    ]
    assert {r["metadata"].get("reason") for r in erasures} >= {"unconfirmed_signup_purge"}
    suppressions = await world.rows(
        a,
        "select id from marketing_suppressions where organization_id = %s and email_hash = %s",
        (a.id, email_hash(world.settings, a.id, lone)),
    )
    assert suppressions == []
    # The log keeps the row, without the contact or the hash.
    lone_rows = [r for r in await signups(world, a) if r["person_id"] is None]
    assert len(lone_rows) == 1 and lone_rows[0]["email_hash"] is None
    # Running again changes nothing.
    assert await signup.expire_and_purge(db, world.settings, a.id, month) == {
        "expired": 0,
        "purged": 0,
    }


async def test_a_confirmed_or_renewed_signup_is_never_purged(
    world: World, client: httpx.AsyncClient, esp: Esp, db: Database, app: FastAPI
) -> None:
    a = world.a
    created, secret = await ready(world, client, a, esp)
    email = address("bekraftad")
    await post(client, created["id"], secret, payload(email))
    await process(db, esp, app)
    (pending,) = await consents(world, a, email)
    await world.run(a, lambda conn: consent.confirm_double_opt_in(conn, a.id, pending["id"]))
    assert (await signups(world, a))[0]["status"] == "confirmed"

    month = clock.now() + timedelta(days=31)
    assert await signup.expire_and_purge(db, world.settings, a.id, month) == {
        "expired": 0,
        "purged": 0,
    }
    assert await people_with(world, a, email)
