"""Retention review, "Gallring" (#117), against a real Postgres: which contacts the
nightly scan flags (fake clock), that it never deletes, what counts as activity, "Behåll",
the bulk erasure, permissions and isolation between two organizations."""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from psycopg.types.json import Jsonb

from crm.core import clock
from crm.core.config import get_settings
from crm.core.db import Database
from crm.gdpr import journal
from crm.privacy import retention
from crm.privacy.activity import touch_contact_activity
from crm.tenant.tx import system_tx
from crm.worker.jobs.retention_scan import retention_scan

from .conftest import AppConnection, HarnessDatabase
from .tenancy import add_member, create_org, create_user, in_context, sign_in

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 1, 2, 30, tzinfo=UTC)  # 03:30 in Stockholm


def months_ago(months: int) -> datetime:
    return NOW - timedelta(days=months * 30.5)


@pytest.fixture(autouse=True)
def journal_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "gdpr-journal"
    monkeypatch.setenv("GDPR_JOURNAL_DIR", str(directory))
    get_settings.cache_clear()
    return directory


@pytest.fixture
async def db(test_database: HarnessDatabase) -> AsyncIterator[Database]:
    database = Database(test_database.app_url, max_size=2)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


@dataclass
class Org:
    id: uuid.UUID
    slug: str
    admin: uuid.UUID
    member: uuid.UUID
    stages: dict[str, uuid.UUID]
    people: dict[str, uuid.UUID] = field(default_factory=dict)


async def _id(conn: AppConnection, query: str, params: tuple[Any, ...]) -> uuid.UUID:
    cur = await conn.execute(query.encode(), params)
    row = await cur.fetchone()
    assert row is not None
    return row["id"]


async def _org(owner: AppConnection, name: str) -> Org:
    slug = f"gallring-{uuid.uuid4().hex[:10]}"
    org_id = await create_org(owner, name, slug)
    admin, member = await create_user(owner), await create_user(owner)
    await add_member(owner, org_id, admin, "admin")
    await add_member(owner, org_id, member, "member")
    async with in_context(owner, org_id=org_id, user_id=admin):
        pipeline = await _id(
            owner,
            "insert into pipelines (organization_id, name, kind, currency, position)"
            " values (%s, 'Gallring', 'sales', 'SEK', 97) returning id",
            (org_id,),
        )
        stages = {}
        for position, category in enumerate(("open", "won", "lost")):
            stages[category] = await _id(
                owner,
                "insert into pipeline_stages (organization_id, pipeline_id, key, name, category,"
                " position) values (%s, %s, %s, %s, %s, %s) returning id",
                (org_id, pipeline, category, category.title(), category, position),
            )
    return Org(org_id, slug, admin, member, stages)


async def _person(
    owner: AppConnection,
    org: Org,
    key: str,
    *,
    months: int,
    deal: str | None = None,
    company_status: str | None = None,
    keep_until: str | None = None,
    deleted: bool = False,
    flagged: bool = False,
) -> uuid.UUID:
    """A contact whose last activity was `months` ago, with what may exempt it."""
    async with in_context(owner, org_id=org.id, user_id=org.admin):
        company = None
        if company_status:
            company = await _id(
                owner,
                "insert into companies (organization_id, name, status) values (%s, %s, %s)"
                " returning id",
                (org.id, f"Bolag {key}", company_status),
            )
        person = await _id(
            owner,
            "insert into people (organization_id, first_name, last_name, outreach_status,"
            " company_id, last_activity_at, retention_keep_until, deleted_at,"
            " retention_flagged_at) values (%s, 'Test', %s, 'not_contacted', %s, %s, %s, %s, %s)"
            " returning id",
            (
                org.id,
                key,
                company,
                months_ago(months),
                keep_until,
                NOW if deleted else None,
                months_ago(1) if flagged else None,
            ),
        )
        if deal:
            pipeline = await _id(
                owner, "select pipeline_id as id from pipeline_stages where id = %s",
                (org.stages[deal],),
            )  # fmt: skip
            await owner.execute(
                "insert into deals (organization_id, name, pipeline_id, stage_id, currency,"
                " position, primary_contact_id) values (%s, %s, %s, %s, 'SEK', %s, %s)",
                (org.id, f"Affär {key}", pipeline, org.stages[deal], key, person),
            )
    org.people[key] = person
    return person


@pytest.fixture
async def world(owner_conn: AppConnection) -> dict[str, Org]:
    a, b = await _org(owner_conn, "Gallring A"), await _org(owner_conn, "Gallring B")
    # A keeps the default 24 months.
    await _person(owner_conn, a, "gammal", months=30)
    await _person(owner_conn, a, "ny", months=3)
    await _person(owner_conn, a, "nästan", months=23)
    await _person(owner_conn, a, "behålls", months=40, keep_until="2027-06-30")
    await _person(owner_conn, a, "behölls", months=40, keep_until="2026-11-30")
    await _person(owner_conn, a, "öppen affär", months=30, deal="open")
    await _person(owner_conn, a, "vunnen affär", months=30, deal="won")
    await _person(owner_conn, a, "förlorad affär", months=30, deal="lost")
    await _person(owner_conn, a, "kund", months=30, company_status="customer")
    await _person(owner_conn, a, "lead", months=30, company_status="lead")
    await _person(owner_conn, a, "borttagen", months=30, deleted=True)
    await _person(owner_conn, a, "redan flaggad", months=30, flagged=True)
    # B has chosen 6 months and its own exemptions: lost deals, nothing else.
    async with in_context(owner_conn, org_id=b.id, user_id=b.admin):
        await owner_conn.execute(
            "update organizations set settings = settings || %s where id = %s",
            (
                Jsonb(
                    {
                        "privacy": {
                            "stale_after_months": 6,
                            "retention_exempt_stage_ids": [str(b.stages["lost"])],
                            "retention_exempt_company_statuses": [],
                        }
                    }
                ),
                b.id,
            ),
        )
    await _person(owner_conn, b, "åtta månader", months=8)
    await _person(owner_conn, b, "vunnen affär", months=8, deal="won")
    await _person(owner_conn, b, "förlorad affär", months=8, deal="lost")
    await _person(owner_conn, b, "kund", months=8, company_status="customer")
    return {"a": a, "b": b}


async def _flagged(owner: AppConnection, org: Org) -> set[str]:
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            "select last_name from people where organization_id = %s"
            " and retention_flagged_at is not null",
            (org.id,),
        )
        return {row["last_name"] for row in await cur.fetchall()}


async def _row(owner: AppConnection, org: Org, person: uuid.UUID) -> dict[str, Any]:
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            "select last_activity_at, updated_at, retention_flagged_at, retention_keep_until,"
            " retention_keep_reason from people where id = %s",
            (person,),
        )
        row = await cur.fetchone()
    assert row is not None
    return row


async def test_the_scan_flags_exactly_the_stale_contacts_and_deletes_nothing(
    owner_conn: AppConnection, db: Database, world: dict[str, Org]
) -> None:
    a, b = world["a"], world["b"]
    cur = await owner_conn.execute("select count(*) as n from people")
    before = await cur.fetchone()

    async with system_tx(db, a.id) as conn:
        flagged = await retention.scan_org(conn, a.id, NOW)

    assert {p for p, i in a.people.items() if i in flagged} == {
        "gammal",
        "behölls",  # the keep date has passed
        "förlorad affär",
        "lead",
    }
    assert await _flagged(owner_conn, a) == {
        "gammal",
        "behölls",
        "förlorad affär",
        "lead",
        "redan flaggad",  # untouched, and not reported again
    }
    assert await _flagged(owner_conn, b) == set()  # one organization per scan

    # B's own period and exemptions: lost deals are exempt there, won deals and
    # customers are not.
    async with system_tx(db, b.id) as conn:
        await retention.scan_org(conn, b.id, NOW)
    assert await _flagged(owner_conn, b) == {"åtta månader", "vunnen affär", "kund"}
    assert await _flagged(owner_conn, a) == {
        "gammal", "behölls", "förlorad affär", "lead", "redan flaggad",
    }  # fmt: skip

    # A second run changes nothing, and no row was ever deleted.
    async with system_tx(db, a.id) as conn:
        assert await retention.scan_org(conn, a.id, NOW) == []
    cur = await owner_conn.execute("select count(*) as n from people")
    assert await cur.fetchone() == before

    # The flag is in the contact's history, written by the system.
    async with in_context(owner_conn, org_id=a.id):
        cur = await owner_conn.execute(
            "select actor_type, field from record_events where entity_id = %s"
            " and field = 'retention_flagged_at'",
            (a.people["gammal"],),
        )
        assert await cur.fetchall() == [{"actor_type": "system", "field": "retention_flagged_at"}]


async def test_the_job_scans_every_organization_and_records_its_heartbeat(
    owner_conn: AppConnection, db: Database, world: dict[str, Org]
) -> None:
    with clock.freeze(NOW):
        result = await retention_scan({"db": db})

    assert result["organizations"] >= 2 and result["flagged"] >= 7
    assert "gammal" in await _flagged(owner_conn, world["a"])
    assert "åtta månader" in await _flagged(owner_conn, world["b"])
    cur = await owner_conn.execute(
        "select expected_interval_minutes, last_succeeded_at is not null as ok"
        " from job_heartbeats where job_name = 'retention_scan'"
    )
    assert await cur.fetchone() == {"expected_interval_minutes": 1440, "ok": True}


async def test_activity_moves_the_date_clears_the_flag_and_leaves_no_trace(
    owner_conn: AppConnection, app_conn: AppConnection, world: dict[str, Org]
) -> None:
    a, b = world["a"], world["b"]
    person = a.people["redan flaggad"]
    before = await _row(owner_conn, a, person)

    async with in_context(app_conn, org_id=a.id, user_id=a.member):
        written = await touch_contact_activity(app_conn, a.id, [person, None], at=NOW)
        # Another organization's contact is simply not there.
        assert await touch_contact_activity(app_conn, a.id, b.people["kund"], at=NOW) == 0
        assert await touch_contact_activity(app_conn, a.id, None) == 0
    assert written == 1

    after = await _row(owner_conn, a, person)
    assert after["last_activity_at"] == NOW
    assert after["retention_flagged_at"] is None
    # Bookkeeping: `updated_at` only moved because the flag changed with it ...
    assert after["updated_at"] > before["updated_at"]
    async with in_context(app_conn, org_id=a.id, user_id=a.member):
        # ... a touch of an unflagged contact within the hour writes nothing at all,
        assert await touch_contact_activity(app_conn, a.id, person, at=NOW) == 0
        # and a later one moves only last_activity_at.
        later = NOW + timedelta(hours=2)
        assert await touch_contact_activity(app_conn, a.id, person, at=later) == 1
    final = await _row(owner_conn, a, person)
    assert final["last_activity_at"] == later
    assert final["updated_at"] == after["updated_at"]
    async with in_context(owner_conn, org_id=a.id):
        cur = await owner_conn.execute(
            "select field from record_events where entity_id = %s and field is not null",
            (person,),
        )
        fields = {row["field"] for row in await cur.fetchall()}
    assert "last_activity_at" not in fields  # never in the history
    assert "retention_flagged_at" in fields  # clearing the flag is


async def test_a_members_edit_and_a_linked_note_count_as_activity(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    world: dict[str, Org],
) -> None:
    a = world["a"]
    edited, noted, untouched = a.people["gammal"], a.people["lead"], a.people["behölls"]
    await sign_in(app_conn, client, a.member)

    response = await client.patch(
        f"/api/o/{a.slug}/people/{edited}",
        json={"changes": [{"field": "job_title", "expected": None, "value": "Inköpare"}]},
    )
    assert response.status_code == 200, response.text
    note = await client.post(
        f"/api/o/{a.slug}/notes",
        json={
            "title": "Samtal",
            "body": {"type": "doc", "content": []},
            "links": [{"entity_type": "person", "id": str(noted)}],
        },
    )
    assert note.status_code in (200, 201), note.text

    recent = datetime.now(UTC) - timedelta(minutes=5)
    assert (await _row(owner_conn, a, edited))["last_activity_at"] > recent
    assert (await _row(owner_conn, a, noted))["last_activity_at"] > recent
    assert (await _row(owner_conn, a, untouched))["last_activity_at"] < recent


async def test_keep_needs_a_reason_and_shows_in_the_contacts_history(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    db: Database,
    world: dict[str, Org],
) -> None:
    a, b = world["a"], world["b"]
    for org in (a, b):
        async with system_tx(db, org.id) as conn:
            await retention.scan_org(conn, org.id, NOW)
    base = f"/api/o/{a.slug}/privacy/retention"

    # Members see nothing of it.
    await sign_in(app_conn, client, a.member)
    assert (await client.get(base)).status_code == 403
    assert (await client.get(f"{base}/count")).status_code == 403
    keep_body = {
        "contact_ids": [str(a.people["gammal"])],
        "keep_until": "2099-01-01",
        "reason": "Aktuell nästa säsong",
    }
    assert (await client.post(f"{base}/keep", json=keep_body)).status_code == 403

    await sign_in(app_conn, client, a.admin)
    listed = (await client.get(base)).json()
    assert listed["count"] == 5 and listed["bulk_limit"] == 100
    # Only this organization's contacts, the longest untouched first.
    assert {c["id"] for c in listed["contacts"]} == {
        str(a.people[key])
        for key in ("gammal", "behölls", "förlorad affär", "lead", "redan flaggad")
    }
    assert listed["contacts"][0]["name"] == "Test behölls"
    assert {c["legal_basis"] for c in listed["contacts"]} == {"legitimate_interest"}
    assert next(c for c in listed["contacts"] if c["name"] == "Test lead")["company_name"] == (
        "Bolag lead"
    )
    assert (await client.get(f"{base}/count")).json() == {"count": 5}

    # A reason is required, the date must be in the future, and only flagged contacts
    # of this organization can be kept.
    for body in (
        {**keep_body, "reason": "   "},
        {**keep_body, "reason": ""},
        {**keep_body, "keep_until": "2020-01-01"},
    ):
        assert (await client.post(f"{base}/keep", json=body)).status_code == 422, body
    for foreign in (b.people["kund"], a.people["ny"], uuid.uuid4()):
        refused = await client.post(
            f"{base}/keep", json={**keep_body, "contact_ids": [str(foreign)]}
        )
        assert refused.status_code == 404
    assert (await _row(owner_conn, a, a.people["gammal"]))["retention_keep_until"] is None
    assert "kund" in await _flagged(owner_conn, b)

    kept = await client.post(f"{base}/keep", json=keep_body)
    assert kept.status_code == 200, kept.text
    assert kept.json() == {"kept": 1, "count": 4}
    row = await _row(owner_conn, a, a.people["gammal"])
    assert row["retention_flagged_at"] is None
    assert str(row["retention_keep_until"]) == "2099-01-01"
    assert row["retention_keep_reason"] == "Aktuell nästa säsong"
    async with in_context(owner_conn, org_id=a.id):
        cur = await owner_conn.execute(
            "select field, actor_user_id from record_events where entity_id = %s"
            " and field like 'retention_keep%%' order by field",
            (a.people["gammal"],),
        )
        assert await cur.fetchall() == [
            {"field": "retention_keep_reason", "actor_user_id": a.admin},
            {"field": "retention_keep_until", "actor_user_id": a.admin},
        ]
        cur = await owner_conn.execute(
            "select target_id, metadata from audit_log where organization_id = %s"
            " and action = 'privacy.retention_kept'",
            (a.id,),
        )
        assert await cur.fetchall() == [
            {"target_id": a.people["gammal"], "metadata": {"keep_until": "2099-01-01"}}
        ]
    # Kept until then: the next scan leaves the contact alone.
    async with system_tx(db, a.id) as conn:
        assert await retention.scan_org(conn, a.id, NOW) == []


async def test_bulk_erasure_writes_one_erasure_per_contact_and_refuses_too_many(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    db: Database,
    world: dict[str, Org],
    journal_dir: Path,
) -> None:
    a, b = world["a"], world["b"]
    for org in (a, b):
        async with system_tx(db, org.id) as conn:
            await retention.scan_org(conn, org.id, NOW)
    url = f"/api/o/{a.slug}/privacy/retention/erase"
    chosen = [str(a.people["lead"]), str(a.people["förlorad affär"])]

    await sign_in(app_conn, client, a.member)
    assert (
        await client.post(url, json={"contact_ids": chosen, "confirmation": "RADERA"})
    ).status_code == 403

    await sign_in(app_conn, client, a.admin)
    too_many = [str(uuid.uuid4()) for _ in range(101)]
    assert (
        await client.post(url, json={"contact_ids": too_many, "confirmation": "RADERA"})
    ).status_code == 422
    unconfirmed = await client.post(url, json={"contact_ids": chosen, "confirmation": "ja"})
    assert unconfirmed.json()["error"]["code"] == "confirmation_required"
    # Another organization's contact, or one that is not flagged, stops the whole request.
    for other in (b.people["kund"], a.people["ny"]):
        mixed = await client.post(
            url, json={"contact_ids": [*chosen, str(other)], "confirmation": "RADERA"}
        )
        assert mixed.status_code == 404
    async with in_context(owner_conn, org_id=a.id):
        cur = await owner_conn.execute("select count(*) as n from gdpr_erasure_log")
        assert await cur.fetchone() == {"n": 0}

    done = await client.post(url, json={"contact_ids": chosen, "confirmation": "RADERA"})

    assert done.status_code == 200, done.text
    assert done.json() == {"erased": 2, "notes_to_review": [], "count": 3}
    async with in_context(owner_conn, org_id=a.id):
        cur = await owner_conn.execute(
            "select subject_contact_id, reason, erased_by from gdpr_erasure_log"
            " where organization_id = %s",
            (a.id,),
        )
        log = await cur.fetchall()
        cur = await owner_conn.execute(
            "select count(*) as n from people where id = any(%s)", ([uuid.UUID(c) for c in chosen],)
        )
        assert await cur.fetchone() == {"n": 0}
    assert sorted(log, key=lambda r: str(r["subject_contact_id"])) == sorted(
        (
            {"subject_contact_id": uuid.UUID(c), "reason": "retention", "erased_by": a.admin}
            for c in chosen
        ),
        key=lambda r: str(r["subject_contact_id"]),
    )
    # One journal line per erased contact; organization B is untouched.
    assert len(list(journal.read(journal_dir))) == 2
    assert await _flagged(owner_conn, b) == {"åtta månader", "vunnen affär", "kund"}


async def _company_statuses(owner: AppConnection, org: Org, *values: str) -> None:
    async with in_context(owner, org_id=org.id, user_id=org.admin):
        for position, value in enumerate(values):
            await owner.execute(
                "insert into field_options (organization_id, object_type, field_key, value,"
                " label, position) values (%s, 'company', 'status', %s, %s, %s)",
                (org.id, value, value.title(), position),
            )


async def test_admins_choose_the_exemptions_and_the_scan_follows_them(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    db: Database,
    world: dict[str, Org],
) -> None:
    """Inställningar → Integritet → "Undantag från gallring" (#383)."""
    a, b = world["a"], world["b"]
    await _company_statuses(owner_conn, a, "lead", "customer", "partner")
    await _company_statuses(owner_conn, b, "sponsor")
    url = f"/api/o/{a.slug}/settings/privacy"
    choice = {
        "retention_exempt_stage_ids": [str(a.stages["lost"])] * 2,
        "retention_exempt_company_statuses": ["lead", "lead"],
    }

    await sign_in(app_conn, client, a.member)
    assert (await client.get(url)).json()["settings"]["retention_exempt_stage_ids"] is None
    assert (await client.put(url, json=choice)).status_code == 403

    # Only this organization's stages and company statuses; nothing is saved otherwise.
    await sign_in(app_conn, client, a.admin)
    for key, bad in (
        ("retention_exempt_stage_ids", [str(a.stages["lost"]), str(b.stages["won"])]),
        ("retention_exempt_stage_ids", [str(uuid.uuid4())]),
        ("retention_exempt_company_statuses", ["lead", "sponsor"]),
        ("retention_exempt_company_statuses", ["okand"]),
    ):
        refused = await client.put(url, json={key: bad, "stale_after_months": 30})
        assert refused.status_code == 422, bad
        error = refused.json()["error"]
        assert (error["code"], error["field"], error["reason"]) == (
            "invalid_field",
            key,
            "not_found",
        )
    saved = (await client.get(url)).json()["settings"]
    assert saved["stale_after_months"] == 24
    assert saved["retention_exempt_stage_ids"] is None
    assert saved["retention_exempt_company_statuses"] is None

    response = await client.put(url, json=choice)
    assert response.status_code == 200, response.text
    saved = response.json()["settings"]
    assert saved["retention_exempt_stage_ids"] == [str(a.stages["lost"])]
    assert saved["retention_exempt_company_statuses"] == ["lead"]
    async with in_context(owner_conn, org_id=a.id):
        cur = await owner_conn.execute(
            "select actor_user_id, metadata from audit_log where organization_id = %s"
            " and action = 'org.settings_updated'",
            (a.id,),
        )
        assert await cur.fetchall() == [
            {
                "actor_user_id": a.admin,
                "metadata": {
                    "section": "privacy",
                    "keys": ["retention_exempt_company_statuses", "retention_exempt_stage_ids"],
                },
            }
        ]

    # The scan follows the choice: lost deals and leads are exempt now; won deals and
    # customers, the defaults, no longer are.
    async with system_tx(db, a.id) as conn:
        flagged = await retention.scan_org(conn, a.id, NOW)
    assert {p for p, i in a.people.items() if i in flagged} == {
        "gammal",
        "behölls",
        "vunnen affär",
        "kund",
    }

    # A chosen stage that is deleted later does not block an unrelated change.
    async with in_context(owner_conn, org_id=a.id, user_id=a.admin):
        await owner_conn.execute(
            "update pipeline_stages set deleted_at = now() where id = %s", (a.stages["lost"],)
        )
    assert (await client.put(url, json={"stale_after_months": 30})).status_code == 200

    # "Välj själv" with nothing ticked, then back to "Standard".
    response = await client.put(
        url, json={"retention_exempt_stage_ids": [], "retention_exempt_company_statuses": []}
    )
    assert response.status_code == 200, response.text
    assert response.json()["settings"]["retention_exempt_stage_ids"] == []
    response = await client.put(
        url, json={"retention_exempt_stage_ids": None, "retention_exempt_company_statuses": None}
    )
    saved = response.json()["settings"]
    assert saved["retention_exempt_stage_ids"] is None
    assert saved["retention_exempt_company_statuses"] is None
