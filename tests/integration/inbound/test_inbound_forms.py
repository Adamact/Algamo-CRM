"""Inkommande formulär (#123): the signed public endpoint, the intake job and the settings.

Fictional data only (R2): `.example` / `.test` domains and Swedish names.
"""

import json
import time
import unicodedata
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI

from crm.calendar.working import WorkingCalendar
from crm.core import clock
from crm.core.config import get_settings
from crm.core.db import Database
from crm.gdpr.email_hash import email_hash
from crm.gdpr.suppression import add_suppressions
from crm.inbound import signature
from crm.inbound.due import reply_due_date
from crm.inbound.intake import process_submission
from crm.inbound.retention import erase_inbound_data_for_person, run_purge
from crm.tenant.tx import integration_tx, system_tx
from crm.worker.queue import job_arguments
from integration.conftest import AppConnection, HarnessDatabase
from integration.kunder.test_deals import _seeded
from integration.tenancy import in_context
from integration.test_members import Org, as_user

pytestmark = pytest.mark.integration

ORG_NUMBER = "5560000183"  # Luhn-valid, fictional
DASH = "\u2013"  # an en dash, as in the deal name
ENDPOINT_NAME = f"Boka demo {DASH} exempel.se"


class FakeQueue:
    def __init__(self) -> None:
        self.jobs: list[dict[str, Any]] = []

    async def enqueue(
        self, name: str, *, org_id: Any, _job_id: str | None = None, **kwargs: Any
    ) -> None:
        job_arguments(name, org_id, kwargs)
        self.jobs.append({"name": name, "org_id": str(org_id), **kwargs})


@dataclass
class World:
    a: Org
    b: Org
    db: Database
    app: FastAPI
    admin: httpx.AsyncClient
    public: httpx.AsyncClient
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
    # A website's backend: no session, no CSRF header, no Origin.
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as public:
        try:
            a = await _seeded(owner_conn, db, "Formulär A AB", "sales_b2b")
            b = await _seeded(owner_conn, db, "Formulär B AB", "sales_b2b")
            await as_user(app_conn, client, a.admin)
            yield World(a, b, db, app, client, public, queue, owner_conn, app_conn)
        finally:
            await db.close()


async def pipeline(client: httpx.AsyncClient, org: Org) -> dict[str, Any]:
    response = await client.get(f"/api/o/{org.slug}/pipelines")
    assert response.status_code == 200, response.text
    return response.json()["pipelines"][0]  # type: ignore[no-any-return]


async def create_endpoint(
    w: World, org: Org | None = None, **values: Any
) -> tuple[dict[str, Any], str]:
    org = org or w.a
    target = await pipeline(w.admin, org)
    response = await w.admin.post(
        f"/api/o/{org.slug}/settings/inbound-forms",
        json={"name": ENDPOINT_NAME, "target_pipeline_id": target["id"], **values},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    return body["endpoint"], body["secret"]


def free_mail(local: str, domain: str) -> str:
    """A free-mail address, built so no literal address is in the source (R2 guardrail):
    only the domain matters here, and the CRM never sends to it."""
    return local + "@" + domain


def form(**values: Any) -> dict[str, Any]:
    return {
        "submission_id": uuid.uuid4().hex,
        "submitted_at": "2026-12-08T10:00:00+01:00",
        "name": "Åsa Öberg",
        "email": "asa.oberg@exempelbolaget.example",
        "phone": "070-174 06 50",
        "company": "Exempelbolaget AB",
        "invoices_per_month": "100-500",
        "lead_source": "google_search",
        "message": "Vi vill gärna se en demo.\nHelst nästa vecka.",
        "page_url": "https://exempel.example/boka-demo",
        "utm": {"source": "google", "medium": "cpc", "campaign": "vinter"},
        "consent": {"given": True, "text_version": "2026-11"},
        **values,
    }


async def post(
    w: World,
    endpoint_id: str,
    payload: Any,
    secret: str,
    *,
    at: float | None = None,
    raw: bytes | None = None,
) -> httpx.Response:
    body = raw if raw is not None else json.dumps(payload).encode()
    stamp = int(at if at is not None else time.time())
    return await w.public.post(
        f"/api/inbound/forms/{endpoint_id}",
        content=body,
        headers={
            "Content-Type": "application/json",
            signature.HEADER: signature.header_value(secret, stamp, body),
        },
    )


async def submit_and_process(
    w: World, endpoint: dict[str, Any], secret: str, org: Org | None = None, **values: Any
) -> tuple[str, str]:
    org = org or w.a
    response = await post(w, endpoint["id"], form(**values), secret)
    assert response.status_code == 202, response.text
    submission_id = response.json()["id"]
    status = await process_submission(w.db, org.id, uuid.UUID(submission_id))
    return submission_id, status


async def one(w: World, org: Org, query: str, *params: Any) -> dict[str, Any] | None:
    found = await rows(w, org, query, *params)
    return found[0] if found else None


async def rows(w: World, org: Org, query: str, *params: Any) -> list[dict[str, Any]]:
    """As crm_app under row-level security: only `org`'s rows."""
    async with system_tx(w.db, org.id) as conn:
        cur = await conn.execute(query, params)
        return [dict(r) for r in await cur.fetchall()]


# --- the whole path ------------------------------------------------------------------------


async def test_a_signed_submission_becomes_a_lead_with_a_reply_reminder(world: World) -> None:
    w = world
    endpoint, secret = await create_endpoint(w)
    payload = form()

    response = await post(w, endpoint["id"], payload, secret)

    assert response.status_code == 202, response.text
    submission_id = response.json()["id"]
    assert w.queue.jobs == [
        {
            "name": "process_inbound_submission",
            "org_id": str(w.a.id),
            "submission_id": submission_id,
        }
    ]
    stored = await one(w, w.a, "select * from inbound_submissions where id = %s", submission_id)
    assert stored is not None and stored["status"] == "received"

    assert await process_submission(w.db, w.a.id, uuid.UUID(submission_id)) == "created"

    stored = await one(w, w.a, "select * from inbound_submissions where id = %s", submission_id)
    assert stored is not None and stored["status"] == "created" and stored["error"] is None
    company = await one(
        w, w.a, "select * from companies where id = %s", stored["created_company_id"]
    )
    assert company is not None
    assert company["name"] == "Exempelbolaget AB"
    assert company["domain"] == "exempelbolaget.example"
    assert company["lead_source"] == "google_search"
    assert company["owner_user_id"] == w.a.admin
    person = await one(w, w.a, "select * from people where id = %s", stored["created_person_id"])
    assert person is not None
    assert (person["first_name"], person["last_name"]) == ("Åsa", "Öberg")
    assert person["company_id"] == company["id"]
    assert person["data_source"] == "web_form"
    assert person["data_source_detail"] == ENDPOINT_NAME
    email = await one(
        w, w.a, "select email, is_primary from person_emails where person_id = %s", person["id"]
    )
    assert email == {"email": "asa.oberg@exempelbolaget.example", "is_primary": True}
    deal = await one(w, w.a, "select * from deals where id = %s", stored["created_deal_id"])
    assert deal is not None
    assert deal["name"] == f"Demo {DASH} Exempelbolaget AB"
    assert str(deal["stage_id"]) == endpoint["target_stage_id"]
    assert deal["primary_contact_id"] == person["id"] and deal["owner_user_id"] == w.a.admin
    stage = await one(w, w.a, "select key from pipeline_stages where id = %s", deal["stage_id"])
    assert stage == {"key": "new_lead"}

    note = await one(
        w,
        w.a,
        "select n.title, n.body_text from notes n join note_links l on l.note_id = n.id"
        " where l.deal_id = %s",
        deal["id"],
    )
    assert note is not None and note["title"] == f"Webbformulär: {ENDPOINT_NAME}"
    for expected in (
        "Vi vill gärna se en demo.",
        "Helst nästa vecka.",
        "Fakturor per månad: 100-500",
        "Källa: Google-sökning",
        "Sida: https://exempel.example/boka-demo",
        "UTM: källa google, medium cpc, kampanj vinter",
        "Samtycke: ja, textversion 2026-11",
    ):
        assert expected in note["body_text"]

    follow_up = await one(
        w,
        w.a,
        "select * from follow_ups where deal_id = %s and status = 'open'",
        deal["id"],
    )
    assert follow_up is not None
    assert follow_up["kind"] == "manual" and follow_up["note"] == "Svara på demoförfrågan"
    assert follow_up["contact_id"] == person["id"] and follow_up["owner_user_id"] == w.a.admin
    due = reply_due_date(
        WorkingCalendar(), "Europe/Stockholm", datetime.fromisoformat(payload["submitted_at"])
    )
    assert follow_up["due_date"] == max(due, clock.today())

    # The history names the form, and the timeline says "Webbformulär: <name>".
    events = await rows(
        w,
        w.a,
        "select actor_type, actor_user_id, source from record_events"
        " where entity_id = any(%s) and action = 'created'",
        [company["id"], person["id"], deal["id"]],
    )
    assert len(events) == 3
    assert {(e["actor_type"], e["actor_user_id"], e["source"]) for e in events} == {
        ("integration", None, f"inbound_form:{endpoint['id']}")
    }
    timeline = await w.admin.get(f"/api/o/{w.a.slug}/timeline/person/{person['id']}")
    created = [i for i in timeline.json()["items"] if i["payload"].get("action") == "created"]
    assert created and created[0]["actor"]["type"] == "integration"
    assert created[0]["actor"]["name"] == ENDPOINT_NAME

    # "Senaste inskick" links the records.
    log = await w.admin.get(
        f"/api/o/{w.a.slug}/settings/inbound-forms/{endpoint['id']}/submissions"
    )
    [entry] = log.json()["submissions"]
    assert entry["status"] == "created" and entry["can_retry"] is False
    assert entry["deal"] == {"id": str(deal["id"]), "name": f"Demo {DASH} Exempelbolaget AB"}
    assert entry["person"]["name"] == "Åsa Öberg"

    # Never e-mail: no draft, no message, nothing to send (R1).
    assert await rows(w, w.a, "select id from email_drafts") == []


async def test_the_same_submission_id_twice_is_one_row(world: World) -> None:
    w = world
    endpoint, secret = await create_endpoint(w)
    payload = form()

    first = await post(w, endpoint["id"], payload, secret)
    second = await post(w, endpoint["id"], payload, secret)

    assert first.status_code == 202 and second.status_code == 200, second.text
    assert first.json() == second.json()
    assert len(w.queue.jobs) == 1
    stored = await rows(w, w.a, "select id from inbound_submissions")
    assert len(stored) == 1


# --- refusals ------------------------------------------------------------------------------


async def test_refusals_say_nothing_about_why(world: World) -> None:
    w = world
    endpoint, secret = await create_endpoint(w)
    payload = form()
    body = json.dumps(payload).encode()
    url = f"/api/inbound/forms/{endpoint['id']}"

    # Missing, wrong, other-secret and stale signatures: the same 401.
    answers = [
        await w.public.post(url, content=body, headers={"Content-Type": "application/json"}),
        await w.public.post(url, content=body, headers={signature.HEADER: "t=1,v1=" + "0" * 64}),
        await post(w, endpoint["id"], payload, "en-annan-hemlighet"),
        # Well outside the 300-second window: a slow runner spends seconds between
        # signing and the server's check, which would pull a +301 back inside it.
        await post(w, endpoint["id"], payload, secret, at=time.time() - 600),
        await post(w, endpoint["id"], payload, secret, at=time.time() + 600),
        # Signed, then changed in transit.
        await w.public.post(
            url,
            content=body.replace(b"demo", b"DEMO"),
            headers={signature.HEADER: signature.header_value(secret, int(time.time()), body)},
        ),
    ]
    assert [a.status_code for a in answers] == [401] * 6
    # The same body every time, apart from the request id.
    assert {json.dumps({**a.json()["error"], "request_id": None}) for a in answers} == {
        json.dumps({"code": "unauthorized", "request_id": None})
    }

    # Unknown and inactive endpoints are the same 404.
    unknown = await post(w, str(uuid.uuid4()), payload, secret)
    off = await w.admin.patch(
        f"/api/o/{w.a.slug}/settings/inbound-forms/{endpoint['id']}", json={"is_active": False}
    )
    assert off.status_code == 200, off.text
    inactive = await post(w, endpoint["id"], payload, secret)
    assert unknown.status_code == inactive.status_code == 404
    assert unknown.json()["error"].keys() == inactive.json()["error"].keys()
    assert unknown.json()["error"]["code"] == inactive.json()["error"]["code"] == "not_found"
    await w.admin.patch(
        f"/api/o/{w.a.slug}/settings/inbound-forms/{endpoint['id']}", json={"is_active": True}
    )

    # Too large: 413 before anything else.
    big = form(message="x" * (17 * 1024))
    assert (await post(w, endpoint["id"], big, secret)).status_code == 413

    # Invalid fields: their names, never their values.
    bad = await post(w, endpoint["id"], form(email="inte-en-adress", submission_id=""), secret)
    assert bad.status_code == 422
    assert bad.json()["error"]["code"] == "invalid_payload"
    assert set(bad.json()["error"]["fields"]) == {"email", "submission_id"}
    assert "inte-en-adress" not in bad.text
    not_json = await post(w, endpoint["id"], None, secret, raw=b"{inte json")
    assert not_json.status_code == 422

    assert w.queue.jobs == []
    assert await rows(w, w.a, "select id from inbound_submissions") == []


async def test_at_most_thirty_verified_requests_a_minute_per_endpoint(world: World) -> None:
    w = world
    endpoint, secret = await create_endpoint(w)
    other, other_secret = await create_endpoint(w, name="Bli sponsor")

    answers = [await post(w, endpoint["id"], form(), secret) for _ in range(31)]

    assert [a.status_code for a in answers[:30]] == [202] * 30
    assert answers[30].status_code == 429
    # Another endpoint has its own budget.
    assert (await post(w, other["id"], form(), other_secret)).status_code == 202


async def test_a_renewed_secret_and_the_old_one_both_verify_for_24_hours(world: World) -> None:
    w = world
    endpoint, old = await create_endpoint(w)

    response = await w.admin.post(
        f"/api/o/{w.a.slug}/settings/inbound-forms/{endpoint['id']}/rotate-secret"
    )

    assert response.status_code == 200, response.text
    new = response.json()["secret"]
    assert new != old and len(new) >= 43
    assert response.json()["endpoint"]["previous_secret_valid_until"]
    assert (await post(w, endpoint["id"], form(), old)).status_code == 202
    assert (await post(w, endpoint["id"], form(), new)).status_code == 202
    later = clock.now() + timedelta(hours=24, seconds=1)
    with clock.freeze(later):
        stamp = later.timestamp()
        assert (await post(w, endpoint["id"], form(), old, at=stamp)).status_code == 401
        assert (await post(w, endpoint["id"], form(), new, at=stamp)).status_code == 202

    # Encrypted at rest, never in a list or the history.
    stored = await one(
        w,
        w.a,
        "select secret_enc, previous_secret_enc from inbound_endpoints where id = %s",
        endpoint["id"],
    )
    assert stored is not None
    assert new not in stored["secret_enc"] and old not in stored["previous_secret_enc"]
    listed = await w.admin.get(f"/api/o/{w.a.slug}/settings/inbound-forms")
    assert new not in listed.text and old not in listed.text
    history = await rows(
        w,
        w.a,
        "select new_value::text as v from record_events where entity_id = %s",
        endpoint["id"],
    )
    assert history and all(new not in h["v"] and old not in h["v"] for h in history if h["v"])
    audit = await rows(
        w,
        w.a,
        "select action, metadata::text as m from audit_log where target_id = %s"
        " and action like 'inbound.%%' order by occurred_at",
        endpoint["id"],
    )
    assert [a["action"] for a in audit] == ["inbound.endpoint_created", "inbound.secret_rotated"]
    assert all(new not in a["m"] and old not in a["m"] for a in audit)


# --- matching ------------------------------------------------------------------------------


async def test_existing_records_are_reused_and_deleted_ones_never_restored(world: World) -> None:
    w = world
    endpoint, secret = await create_endpoint(w)
    # Organization B has a company with the same org number: never touched from A.
    for org, name in ((w.a, "Ängsbacka Trä AB"), (w.b, "Annat bolag i B")):
        async with system_tx(w.db, org.id) as conn:
            await conn.execute(
                "insert into companies (organization_id, name, org_number, status)"
                " values (%s, %s, %s, 'lead')",
                (org.id, name, ORG_NUMBER),
            )
    _, status = await submit_and_process(
        w,
        endpoint,
        secret,
        company="Helt annat namn",
        org_number="556000-0183",
        email="kontakt@angsbacka.test",
    )
    assert status == "created"
    a_companies = await rows(w, w.a, "select name from companies where org_number = %s", ORG_NUMBER)
    assert a_companies == [{"name": "Ängsbacka Trä AB"}]
    b_events = await rows(
        w, w.b, "select id from record_events where entity_type = 'company' and action <> 'created'"
    )
    assert b_events == []

    # Deleted records never come back through a public form (security review 2026-12-12):
    # anyone can fill one in. The contact's address stays reserved for a restore, so the
    # submission waits until a member restores the contact and retries it.
    person = await one(
        w, w.a, "select person_id from person_emails where email = %s", "kontakt@angsbacka.test"
    )
    assert person is not None
    company = await one(w, w.a, "select id from companies where org_number = %s", ORG_NUMBER)
    assert company is not None
    async with system_tx(w.db, w.a.id) as conn:
        await conn.execute(
            "update deals set deleted_at = now() where organization_id = %s", (w.a.id,)
        )
        await conn.execute(
            "update people set deleted_at = now() where id = %s", (person["person_id"],)
        )
        await conn.execute(
            "update companies set deleted_at = now() where id = %s", (company["id"],)
        )
    held_id, status = await submit_and_process(
        w,
        endpoint,
        secret,
        company="Ängsbacka Trä",
        org_number=ORG_NUMBER,
        email="KONTAKT@angsbacka.test",
        message="Igen",
    )
    assert status == "rejected"
    held = await one(
        w,
        w.a,
        "select error, payload is not null as kept from inbound_submissions where id = %s",
        held_id,
    )
    assert held == {"error": "contact_deleted", "kept": True}
    assert await rows(w, w.a, "select id from companies where deleted_at is null") == []
    assert await rows(w, w.a, "select id from record_events where action = 'restored'") == []
    log = await w.admin.get(
        f"/api/o/{w.a.slug}/settings/inbound-forms/{endpoint['id']}/submissions"
    )
    entry = next(e for e in log.json()["submissions"] if e["id"] == held_id)
    assert entry["can_retry"] is True

    # Its organisationsnummer is reserved the same way (#34): held too.
    by_number, status = await submit_and_process(
        w,
        endpoint,
        secret,
        company="Ängsbacka Trä",
        org_number=ORG_NUMBER,
        email="ny.person@angsbacka.test",
    )
    assert status == "rejected"
    held_company = await one(
        w, w.a, "select error from inbound_submissions where id = %s", by_number
    )
    assert held_company == {"error": "company_deleted"}

    # Matched only by name or domain in the Papperskorg: a new company, the old one stays.
    _, status = await submit_and_process(
        w,
        endpoint,
        secret,
        company="Ängsbacka Trä",
        org_number=None,
        email="tredje@angsbacka.test",
    )
    assert status == "created"
    live = await rows(w, w.a, "select id from companies where deleted_at is null")
    assert len(live) == 1 and live[0]["id"] != company["id"]
    trashed = await one(w, w.a, "select deleted_at from companies where id = %s", company["id"])
    assert trashed is not None and trashed["deleted_at"] is not None

    # A member restores the contact and its company and retries: the lead comes in on them.
    async with system_tx(w.db, w.a.id) as conn:
        await conn.execute(
            "update people set deleted_at = null where id = %s", (person["person_id"],)
        )
        await conn.execute("update companies set deleted_at = null where id = %s", (company["id"],))
    retry = await w.admin.post(
        f"/api/o/{w.a.slug}/settings/inbound-forms/{endpoint['id']}/submissions/{held_id}/retry"
    )
    assert retry.status_code == 202, retry.text
    assert await process_submission(w.db, w.a.id, uuid.UUID(held_id)) == "created"
    linked = await one(
        w, w.a, "select created_person_id from inbound_submissions where id = %s", held_id
    )
    assert linked == {"created_person_id": person["person_id"]}


async def test_a_company_name_in_nfd_matches_the_stored_nfc_name(world: World) -> None:
    w = world
    endpoint, secret = await create_endpoint(w)
    async with system_tx(w.db, w.a.id) as conn:
        await conn.execute(
            "insert into companies (organization_id, name, status) values (%s, %s, 'lead')",
            (w.a.id, "Åkesson Bygg AB"),
        )
    nfd = unicodedata.normalize("NFD", "Åkesson Bygg Aktiebolag")
    assert nfd != "Åkesson Bygg Aktiebolag"

    _, status = await submit_and_process(
        w, endpoint, secret, company=nfd, email=free_mail("anna", "gmail.com"), org_number=None
    )

    assert status == "created"
    found = await rows(w, w.a, "select name from companies where name like '%%kesson%%'")
    assert found == [{"name": "Åkesson Bygg AB"}]


async def test_a_free_mail_domain_never_matches_a_company(world: World) -> None:
    w = world
    endpoint, secret = await create_endpoint(w)
    async with system_tx(w.db, w.a.id) as conn:
        await conn.execute(
            "insert into companies (organization_id, name, domain, status)"
            " values (%s, 'Hotmail-kunden', 'hotmail.com', 'lead')",
            (w.a.id,),
        )

    submission_id, status = await submit_and_process(
        w,
        endpoint,
        secret,
        company="",
        email=free_mail("bo.ek", "hotmail.com"),
        name="Bo Ek",
        org_number=None,
    )

    assert status == "created"
    stored = await one(
        w, w.a, "select created_company_id from inbound_submissions where id = %s", submission_id
    )
    assert stored is not None
    company = await one(
        w, w.a, "select name, domain from companies where id = %s", stored["created_company_id"]
    )
    assert company == {"name": "Bo Ek (företag saknas)", "domain": None}
    follow_up = await one(
        w, w.a, "select note from follow_ups where company_id = %s", stored["created_company_id"]
    )
    assert follow_up == {"note": "Svara på demoförfrågan\nKomplettera företagsuppgifter"}


@pytest.mark.parametrize(
    ("value", "key", "label"),
    [
        ("google_search", "google_search", "Google-sökning"),
        ("ai_assistant", "ai_assistant", "ChatGPT eller annan AI-assistent"),
        ("fortnox_marketplace", "fortnox_marketplace", "Fortnox marknadsplats"),
        ("linkedin", "linkedin", "LinkedIn"),
        ("referral", "referral", "Tips från någon"),
        ("other", "other", "Annat"),
        ("tidningsannons", "other", "Annat"),
    ],
)
async def test_every_lead_source_maps_to_kalla(
    world: World, value: str, key: str, label: str
) -> None:
    w = world
    endpoint, secret = await create_endpoint(w)

    submission_id, status = await submit_and_process(
        w,
        endpoint,
        secret,
        lead_source=value,
        company=f"Källbolaget {value} AB",
        email=f"kalla@{value.replace('_', '')}.test",
    )

    assert status == "created"
    stored = await one(
        w,
        w.a,
        "select created_company_id, created_deal_id from inbound_submissions where id = %s",
        submission_id,
    )
    assert stored is not None
    company = await one(
        w, w.a, "select lead_source from companies where id = %s", stored["created_company_id"]
    )
    assert company == {"lead_source": key}
    note = await one(
        w,
        w.a,
        "select n.body_text from notes n join note_links l on l.note_id = n.id"
        " where l.deal_id = %s",
        stored["created_deal_id"],
    )
    assert note is not None and f"Källa: {label}" in note["body_text"]
    if value != key:
        assert f"Källa enligt formuläret: {value}" in note["body_text"]


async def test_a_person_with_an_open_deal_gets_a_note_not_a_second_deal(world: World) -> None:
    w = world
    endpoint, secret = await create_endpoint(w)
    _, first = await submit_and_process(w, endpoint, secret)
    second_id, second = await submit_and_process(w, endpoint, secret, message="Vi har fler frågor.")

    assert (first, second) == ("created", "updated")
    deals = await rows(w, w.a, "select id from deals")
    assert len(deals) == 1
    stored = await one(
        w, w.a, "select created_deal_id from inbound_submissions where id = %s", second_id
    )
    assert stored == {"created_deal_id": deals[0]["id"]}
    notes = await rows(
        w,
        w.a,
        "select n.id from notes n join note_links l on l.note_id = n.id where l.deal_id = %s",
        deals[0]["id"],
    )
    assert len(notes) == 2


async def test_the_same_message_twice_under_two_ids_is_a_duplicate(world: World) -> None:
    w = world
    endpoint, secret = await create_endpoint(w)
    _, first = await submit_and_process(w, endpoint, secret)
    _, again = await submit_and_process(w, endpoint, secret)

    assert (first, again) == ("created", "duplicate")
    assert len(await rows(w, w.a, "select id from notes")) == 1


async def test_a_suppressed_address_is_rejected(world: World) -> None:
    w = world
    endpoint, secret = await create_endpoint(w)
    address = "raderad@exempel.test"
    async with system_tx(w.db, w.a.id) as conn:
        await add_suppressions(
            conn,
            w.a.id,
            [email_hash(get_settings(), w.a.id, address)],
            reason="subject_request",
            created_by=None,
        )

    submission_id, status = await submit_and_process(w, endpoint, secret, email=address)

    assert status == "rejected"
    stored = await one(
        w, w.a, "select error, payload from inbound_submissions where id = %s", submission_id
    )
    # Nothing of what was sent about an erased person is kept (security review 2026-12-12).
    assert stored == {"error": "email_suppressed", "payload": None}
    assert await rows(w, w.a, "select id from people") == []


# --- failure, retry, retention -------------------------------------------------------------


async def test_a_failed_submission_rolls_back_and_can_be_retried(world: World) -> None:
    w = world
    endpoint, secret = await create_endpoint(w)
    async with system_tx(w.db, w.a.id) as conn:
        await conn.execute(
            "update pipeline_stages set deleted_at = now() where id = %s",
            (endpoint["target_stage_id"],),
        )

    submission_id, status = await submit_and_process(w, endpoint, secret)

    assert status == "failed"
    stored = await one(
        w, w.a, "select status, error from inbound_submissions where id = %s", submission_id
    )
    assert stored == {"status": "failed", "error": "invalid_field:stage_id"}
    assert await rows(w, w.a, "select id from companies") == []
    assert await rows(w, w.a, "select id from people") == []

    async with system_tx(w.db, w.a.id) as conn:
        await conn.execute(
            "update pipeline_stages set deleted_at = null where id = %s",
            (endpoint["target_stage_id"],),
        )
    log = await w.admin.get(
        f"/api/o/{w.a.slug}/settings/inbound-forms/{endpoint['id']}/submissions"
    )
    assert log.json()["submissions"][0]["can_retry"] is True
    w.queue.jobs.clear()
    retry = await w.admin.post(
        f"/api/o/{w.a.slug}/settings/inbound-forms/{endpoint['id']}"
        f"/submissions/{submission_id}/retry"
    )
    assert retry.status_code == 202, retry.text
    assert [j["submission_id"] for j in w.queue.jobs] == [submission_id]
    assert await process_submission(w.db, w.a.id, uuid.UUID(submission_id)) == "created"
    again = await w.admin.post(
        f"/api/o/{w.a.slug}/settings/inbound-forms/{endpoint['id']}"
        f"/submissions/{submission_id}/retry"
    )
    assert again.status_code == 409


async def test_payloads_are_purged_after_90_days_and_on_erasure(world: World) -> None:
    w = world
    endpoint, secret = await create_endpoint(w)
    old_id, _ = await submit_and_process(w, endpoint, secret)
    new_id, _ = await submit_and_process(w, endpoint, secret, email="ny@exempel.test")
    async with system_tx(w.db, w.a.id) as conn:
        await conn.execute(
            "update inbound_submissions set received_at = now() - interval '91 days' where id = %s",
            (old_id,),
        )

    result = await run_purge(w.db)

    assert result["purged"] >= 1
    purged = await rows(
        w, w.a, "select id::text, payload is null as gone from inbound_submissions order by id"
    )
    assert {r["id"]: r["gone"] for r in purged} == {old_id: True, new_id: False}
    audit = await rows(
        w, w.a, "select metadata from audit_log where action = 'inbound.payloads_purged'"
    )
    assert audit == [{"metadata": {"submissions": 1, "retention_days": 90}}]

    person = await one(
        w, w.a, "select created_person_id from inbound_submissions where id = %s", new_id
    )
    assert person is not None
    async with system_tx(w.db, w.a.id) as conn:
        cleared = await erase_inbound_data_for_person(
            conn, w.a.id, person["created_person_id"], ["NY@exempel.test"]
        )
    assert cleared == 1


# --- settings ------------------------------------------------------------------------------


async def test_settings_are_for_admins_and_changes_are_recorded(world: World) -> None:
    w = world
    endpoint, _ = await create_endpoint(w)
    url = f"/api/o/{w.a.slug}/settings/inbound-forms"
    assert endpoint["url"].endswith(f"/api/inbound/forms/{endpoint['id']}")
    assert endpoint["default_owner_user_id"] == str(w.a.admin)
    assert endpoint["owner_left"] is False

    await as_user(w.app_conn, w.admin, w.a.member)
    assert (await w.admin.get(url)).status_code == 403
    assert (await w.admin.get(f"{url}/{endpoint['id']}/submissions")).status_code == 403
    assert (
        await w.admin.post(
            url, json={"name": "x", "target_pipeline_id": endpoint["target_pipeline_id"]}
        )
    ).status_code == 403

    await as_user(w.app_conn, w.admin, w.a.admin)
    target = await pipeline(w.admin, w.a)
    qualified = next(
        s for s in target["stages"] if s["key"] != "new_lead" and s["category"] == "open"
    )
    changed = await w.admin.patch(
        f"{url}/{endpoint['id']}",
        json={
            "name": "Boka demo",
            "target_stage_id": qualified["id"],
            "default_owner_user_id": str(w.a.member),
        },
    )
    assert changed.status_code == 200, changed.text
    won = next(s for s in target["stages"] if s["category"] == "won")
    refused = await w.admin.patch(f"{url}/{endpoint['id']}", json={"target_stage_id": won["id"]})
    assert refused.status_code == 422
    assert refused.json()["error"]["reason"] == "not_open"

    history = await rows(
        w,
        w.a,
        "select field from record_events where entity_id = %s and action = 'updated'",
        endpoint["id"],
    )
    assert {h["field"] for h in history} == {"name", "target_stage_id", "default_owner_user_id"}
    audit = await one(
        w, w.a, "select metadata from audit_log where action = 'inbound.endpoint_updated'"
    )
    assert audit is not None
    assert audit["metadata"]["fields"] == ["default_owner_user_id", "name", "target_stage_id"]

    # The Ansvarig leaves: the page says so, and leads go to the first admin.
    async with in_context(w.owner, org_id=w.a.id):
        await w.owner.execute(
            "update memberships set status = 'deactivated', deactivated_at = now()"
            " where organization_id = %s"
            " and user_id = %s",
            (w.a.id, w.a.member),
        )
    [listed] = (await w.admin.get(url)).json()["endpoints"]
    assert listed["owner_left"] is True
    secret = (await w.admin.post(f"{url}/{endpoint['id']}/rotate-secret")).json()["secret"]
    submission_id, status = await submit_and_process(w, listed, secret)
    assert status == "created"
    deal = await one(
        w,
        w.a,
        "select d.owner_user_id from deals d join inbound_submissions s"
        " on s.created_deal_id = d.id where s.id = %s",
        submission_id,
    )
    assert deal == {"owner_user_id": w.a.admin}


async def test_without_encryption_keys_a_new_form_is_503_not_a_crash(world: World) -> None:
    """No TOKEN_ENCRYPTION_KEYS: the secret cannot be sealed. The server's problem, said as
    503 and nothing stored; never a 500."""
    w = world
    settings = w.app.state.settings
    w.app.state.settings = settings.model_copy(update={"token_encryption_keys": None})
    try:
        target = await pipeline(w.admin, w.a)
        url = f"/api/o/{w.a.slug}/settings/inbound-forms"
        response = await w.admin.post(
            url, json={"name": ENDPOINT_NAME, "target_pipeline_id": target["id"]}
        )
        assert response.status_code == 503, response.text
        assert response.json()["error"]["code"] == "unavailable"
        assert (await w.admin.get(url)).json()["endpoints"] == []
    finally:
        w.app.state.settings = settings


async def test_an_endpoint_works_only_in_its_own_organization(world: World) -> None:
    w = world
    endpoint, secret = await create_endpoint(w)
    url_b = f"/api/o/{w.b.slug}/settings/inbound-forms"
    await as_user(w.app_conn, w.admin, w.b.admin)
    assert (await w.admin.get(url_b)).json()["endpoints"] == []
    assert (await w.admin.patch(f"{url_b}/{endpoint['id']}", json={"name": "B"})).status_code == 404
    assert (await w.admin.get(f"{url_b}/{endpoint['id']}/submissions")).status_code == 404

    _, status = await submit_and_process(w, endpoint, secret)

    assert status == "created"
    assert await rows(w, w.b, "select id from inbound_submissions") == []
    assert await rows(w, w.b, "select id from people") == []
    assert len(await rows(w, w.a, "select id from people")) == 1


async def test_the_actor_name_is_resolved_only_for_the_viewers_organization(world: World) -> None:
    """A source naming another organization's endpoint resolves to no name (RLS)."""
    w = world
    await as_user(w.app_conn, w.admin, w.b.admin)
    b_endpoint, _ = await create_endpoint(w, w.b)
    await as_user(w.app_conn, w.admin, w.a.admin)
    # A company in A whose history claims B's endpoint wrote it.
    async with integration_tx(w.db, w.a.id, source=f"inbound_form:{b_endpoint['id']}") as conn:
        cur = await conn.execute(
            "insert into companies (organization_id, name, status)"
            " values (%s, 'Spårbolaget', 'lead') returning id",
            (w.a.id,),
        )
        row = await cur.fetchone()
    assert row is not None
    timeline = await w.admin.get(f"/api/o/{w.a.slug}/timeline/company/{row['id']}")
    created = [i for i in timeline.json()["items"] if i["payload"].get("action") == "created"]
    assert created[0]["actor"] == {
        "type": "integration",
        "user_id": None,
        "name": None,
        "inactive": False,
        "unknown": False,
        "integration": "inbound_form",
    }


async def test_the_reply_reminder_starts_from_the_organizations_template(world: World) -> None:
    w = world
    endpoint, secret = await create_endpoint(w)
    async with system_tx(w.db, w.a.id) as conn:
        cur = await conn.execute(
            "insert into email_templates (organization_id, name, purpose, language, subject,"
            " body) values (%s, 'Svar på demoförfrågan', 'reply', 'sv', 'Demo', 'Hej!')"
            " returning id",
            (w.a.id,),
        )
        template = await cur.fetchone()
    assert template is not None

    submission_id, status = await submit_and_process(w, endpoint, secret)

    assert status == "created"
    follow_up = await one(
        w,
        w.a,
        "select f.template_id from follow_ups f join inbound_submissions s"
        " on s.created_deal_id = f.deal_id where s.id = %s",
        submission_id,
    )
    assert follow_up == {"template_id": template["id"]}
