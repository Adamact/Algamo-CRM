"""Contactability (#112): `can_contact`, the queue predicate, lifting a GDPR suppression
and `{integritetslänk}`. Fictional data only (R2)."""

import uuid
from collections.abc import AsyncIterator

import httpx
import pytest

from crm.core.config import get_settings
from crm.core.db import Database
from crm.follow_ups import queue
from crm.gdpr.email_hash import email_hash, normalize_email
from crm.privacy.contactability import CONTACTABLE_SQL, can_contact
from integration.conftest import AppConnection, HarnessDatabase
from integration.kunder.test_deals import World, _seeded
from integration.tenancy import in_context
from integration.test_members import Org, as_user

pytestmark = pytest.mark.integration


@pytest.fixture
async def world(owner_conn: AppConnection, test_database: HarnessDatabase) -> AsyncIterator[World]:
    db = Database(test_database.app_url, max_size=2)
    await db.open()
    try:
        yield World(
            await _seeded(owner_conn, db, "Kontaktbar A AB", "sales_b2b"),
            await _seeded(owner_conn, db, "Kontaktbar B AB", "sales_b2b"),
            db,
        )
    finally:
        await db.close()


async def contact(owner: AppConnection, org: Org, *emails: str, **columns: object) -> uuid.UUID:
    values = {
        "organization_id": org.id,
        "first_name": "Åsa",
        "last_name": "Öberg",
        "outreach_status": "not_contacted",
        **columns,
    }
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            f"insert into people ({', '.join(values)}) values"  # noqa: S608 - test data
            f" ({', '.join(['%s'] * len(values))}) returning id",
            list(values.values()),
        )
        row = await cur.fetchone()
        assert row is not None
        for i, email in enumerate(emails):
            await owner.execute(
                "insert into person_emails (organization_id, person_id, email, is_primary)"
                " values (%s, %s, %s, %s)",
                (org.id, row["id"], email, i == 0),
            )
    person_id: uuid.UUID = row["id"]
    return person_id


async def suppress(owner: AppConnection, org: Org, email: str) -> None:
    async with in_context(owner, org_id=org.id):
        await owner.execute(
            "insert into gdpr_suppressions (organization_id, email_hash, reason)"
            " values (%s, %s, 'subject_request')",
            (org.id, email_hash(get_settings(), org.id, email)),
        )


async def test_can_contact_reasons(owner_conn: AppConnection, world: World) -> None:
    org = world.a
    normal = await contact(owner_conn, org, "asa@exempel-ab.example")
    objected = await contact(owner_conn, org, "objekt@exempel-ab.example", do_not_contact=True)
    erased = await contact(owner_conn, org, normalize_email("Åsa@Exempel-Å.example") or "")
    deleted = await contact(
        owner_conn, org, "borta@exempel-ab.example", deleted_at="2026-12-01T00:00:00Z"
    )
    no_email = await contact(owner_conn, org)
    other_org = await contact(owner_conn, world.b, "asa.b@exempel-ab.example")
    # Case, Unicode and the punycode form are one address (#115).
    await suppress(owner_conn, org, " ÅSA@exempel-å.EXAMPLE ")

    settings = get_settings()
    async with in_context(owner_conn, org_id=org.id):
        found = {
            name: await can_contact(owner_conn, settings, org.id, person)
            for name, person in {
                "normal": normal,
                "objected": objected,
                "erased": erased,
                "deleted": deleted,
                "no_email": no_email,
                "other_org": other_org,
            }.items()
        }
    assert found["normal"].ok and found["normal"].reason is None
    assert {name: check.reason for name, check in found.items() if not check.ok} == {
        "objected": "do_not_contact",
        "erased": "suppressed",
        "deleted": "deleted",
        "no_email": "no_email",
        "other_org": "deleted",
    }


async def test_the_follow_up_queue_uses_the_contactable_predicate(
    owner_conn: AppConnection, world: World
) -> None:
    """The contract of #112 with the follow-up queue: "Kontakta inte" never shows up in
    "Följ upp idag", whatever kind of follow-up. The one other way in, a quote's reminder
    whose Kontaktperson was removed (#121), also requires that the person did not object."""
    assert "(f.contact_id is null or (" + CONTACTABLE_SQL + ")" in queue._QUERY
    assert (
        "or (f.kind = 'quote_expiry' and p.deleted_at is not null and not p.do_not_contact))"
        in queue._QUERY
    )
    org = world.a
    yes = await contact(owner_conn, org, "ja@exempel-ab.example")
    no = await contact(owner_conn, org, "nej@exempel-ab.example", do_not_contact=True)
    async with in_context(owner_conn, org_id=org.id):
        cur = await owner_conn.execute(
            f"select p.id from people p where p.organization_id = %s and {CONTACTABLE_SQL}",  # noqa: S608
            (org.id,),
        )
        ids = {row["id"] for row in await cur.fetchall()}
    assert yes in ids and no not in ids


async def test_only_an_admin_with_a_reason_lifts_a_suppression(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    world: World,
) -> None:
    address = "atervand@exempel-ab.example"
    await suppress(owner_conn, world.a, address)
    await suppress(owner_conn, world.b, address)
    url = f"/api/o/{world.a.slug}/privacy/suppressions/remove"
    reason = "Personen har själv bett om att bli kund"

    await as_user(app_conn, client, world.a.member)
    assert (await client.post(url, json={"email": address, "reason": reason})).status_code == 403
    created = await client.post(
        f"/api/o/{world.a.slug}/people", json={"first_name": "Åter", "emails": [{"email": address}]}
    )
    assert created.status_code == 409
    assert created.json()["error"]["code"] == "email_suppressed"

    await as_user(app_conn, client, world.a.admin)
    missing_reason = await client.post(url, json={"email": address, "reason": "  "})
    assert missing_reason.status_code == 422
    lifted = await client.post(url, json={"email": address.upper(), "reason": reason})
    assert lifted.status_code == 200, lifted.text
    again = await client.post(url, json={"email": address, "reason": reason})
    assert again.status_code == 404

    created = await client.post(
        f"/api/o/{world.a.slug}/people", json={"first_name": "Åter", "emails": [{"email": address}]}
    )
    assert created.status_code == 201, created.text

    async with in_context(owner_conn, org_id=world.a.id):
        cur = await owner_conn.execute(
            "select metadata from audit_log where organization_id = %s"
            " and action = 'gdpr.suppression_removed'",
            (world.a.id,),
        )
        [audit] = await cur.fetchall()
    assert audit["metadata"] == {
        "email_hash": email_hash(get_settings(), world.a.id, address),
        "reason": reason,
    }
    assert address not in str(audit["metadata"])
    # Organization B keeps its own suppression.
    async with in_context(owner_conn, org_id=world.b.id):
        cur = await owner_conn.execute(
            "select count(*) as n from gdpr_suppressions where organization_id = %s",
            (world.b.id,),
        )
        row = await cur.fetchone()
    assert row is not None and row["n"] == 1


async def test_the_privacy_link_variable_is_each_organizations_own(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    body = {"subject": "Hej", "body": "Läs mer: {integritetslänk}"}
    await as_user(app_conn, client, world.a.admin)
    saved = await client.put(
        f"/api/o/{world.a.slug}/settings/privacy",
        json={"privacy_notice_url": "https://kontaktbar-a.example/integritet"},
    )
    assert saved.status_code == 200, saved.text
    a = await client.post(f"/api/o/{world.a.slug}/email-templates/preview", json=body)
    assert a.status_code == 200, a.text
    assert a.json()["body_text"] == "Läs mer: https://kontaktbar-a.example/integritet"
    assert a.json()["missing"] == []

    await as_user(app_conn, client, world.b.admin)
    b = await client.post(f"/api/o/{world.b.slug}/email-templates/preview", json=body)
    assert b.status_code == 200, b.text
    assert "kontaktbar-a" not in b.json()["body_text"]
    assert b.json()["missing"] == ["integritetslänk"]
    assert b.json()["unknown"] == []
