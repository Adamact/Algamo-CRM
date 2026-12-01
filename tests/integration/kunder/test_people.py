"""Contact persons (#36): e-mail rules, identity rule, history, company links, isolation.

All names and addresses are fictional (R2): reserved `.test` / `example.com` domains.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx
import pytest

from crm.core.db import Database
from crm.kunder.people import find_person_by_email
from crm.kunder.templates import seed_kunder_defaults
from crm.tenant.tx import org_tx, system_tx
from integration.conftest import AppConnection, HarnessDatabase
from integration.isolation.schema_checks import table_violations
from integration.tenancy import in_context
from integration.test_members import Org, as_user, make_org
from integration.test_tenant_tx import make_ctx

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class World:
    a: Org
    b: Org
    db: Database


@pytest.fixture
async def world(owner_conn: AppConnection, test_database: HarnessDatabase) -> AsyncIterator[World]:
    a = await make_org(owner_conn, "Kontakter A AB")
    b = await make_org(owner_conn, "Kontakter B AB")
    db = Database(test_database.app_url, max_size=2)
    await db.open()
    try:
        for org in (a, b):
            async with system_tx(db, org.id) as conn:
                await seed_kunder_defaults(conn, org.id, "sales_b2b")
        yield World(a, b, db)
    finally:
        await db.close()


async def person(client: httpx.AsyncClient, org: Org, **values: object) -> httpx.Response:
    body = {"first_name": "Åsa", "last_name": "Öberg", **values}
    return await client.post(f"/api/o/{org.slug}/people", json=body)


async def company(client: httpx.AsyncClient, org: Org, name: str) -> str:
    response = await client.post(f"/api/o/{org.slug}/companies", json={"name": name})
    assert response.status_code == 201, response.text
    return str(response.json()["company"]["id"])


async def test_tables_pass_the_isolation_schema_checks(owner_conn: AppConnection) -> None:
    for table in ("people", "person_emails", "person_tags"):
        assert await table_violations(owner_conn, "public", table) == [], table


async def test_outreach_statuses_per_template_with_system_options(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.reader)

    response = await client.get(
        f"/api/o/{world.a.slug}/field-options",
        params={"object_type": "person", "field_key": "outreach_status"},
    )

    options = response.json()["fields"]["outreach_status"]
    assert [o["value"] for o in options] == [
        "not_contacted",
        "contacted",
        "replied",
        "meeting_booked",
        "demo_done",
        "quote_sent",
        "customer",
        "not_interested",
    ]
    assert [o["value"] for o in options if o["is_default"]] == ["not_contacted"]


async def test_emails_are_unique_per_org_case_insensitive_with_one_primary(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)

    first = await person(
        client,
        world.a,
        emails=[
            {"email": " Anna@Exempel.TEST "},
            {"email": "anna.privat@example.com", "label": "personal"},
        ],
    )
    again = await person(
        client, world.a, first_name="Anna", emails=[{"email": "anna@exempel.test"}]
    )
    invalid = await person(client, world.a, emails=[{"email": "inte-en-adress"}])

    created = first.json()["person"]
    assert [(e["email"], e["is_primary"]) for e in created["emails"]] == [
        ("anna@exempel.test", True),
        ("anna.privat@example.com", False),
    ]
    assert (again.status_code, again.json()["error"]["code"]) == (409, "email_taken")
    assert again.json()["error"]["person_id"] == created["id"]
    assert invalid.json()["error"]["field"] == "email"
    # The same address in another organization is fine.
    await as_user(app_conn, client, world.b.member)
    assert (
        await person(client, world.b, emails=[{"email": "anna@exempel.test"}])
    ).status_code == 201


async def test_removing_the_primary_promotes_the_oldest_and_history_shows_it(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    created = (
        await person(
            client,
            world.a,
            emails=[
                {"email": "forsta@exempel.test"},
                {"email": "andra@exempel.test"},
                {"email": "tredje@exempel.test"},
            ],
        )
    ).json()["person"]
    url = f"/api/o/{world.a.slug}/people/{created['id']}"
    first, second, _ = created["emails"]

    made_primary = await client.patch(f"{url}/emails/{second['id']}", json={"is_primary": True})
    removed = await client.delete(f"{url}/emails/{second['id']}")
    added = await client.post(f"{url}/emails", json={"email": "fjarde@exempel.test"})

    assert [e["email"] for e in made_primary.json()["person"]["emails"] if e["is_primary"]] == [
        "andra@exempel.test"
    ]
    remaining = removed.json()["person"]["emails"]
    assert [(e["email"], e["is_primary"]) for e in remaining] == [
        ("forsta@exempel.test", True),
        ("tredje@exempel.test", False),
    ]
    assert len(added.json()["person"]["emails"]) == 3
    # The database allows only one primary per person.
    async with in_context(owner_conn, org_id=world.a.id):
        with pytest.raises(Exception, match="person_emails_one_primary_key"):
            async with owner_conn.transaction():
                await owner_conn.execute(
                    "update person_emails set is_primary = true where person_id = %s",
                    (created["id"],),
                )
    timeline = (await client.get(f"/api/o/{world.a.slug}/timeline/person/{created['id']}")).json()
    child = [
        (i["payload"]["message_key"], i["payload"]["params"])
        for i in timeline["items"]
        if i["kind"] == "child"
    ]
    assert ("kunder.child.emailRemoved", {"email": "andra@exempel.test"}) in child
    assert ("kunder.child.emailAdded", {"email": "fjarde@exempel.test"}) in child
    assert first["email"] == "forsta@exempel.test"


async def test_a_person_needs_a_name_or_an_email(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)

    nothing = await client.post(f"/api/o/{world.a.slug}/people", json={"job_title": "VD"})
    only_email = await client.post(
        f"/api/o/{world.a.slug}/people", json={"emails": [{"email": "bara.adress@exempel.test"}]}
    )

    assert nothing.json()["error"]["code"] == "person_needs_name_or_email"
    created = only_email.json()["person"]
    assert created["display_name"] == "bara.adress@exempel.test"
    # Removing the only address of a nameless person is refused.
    url = f"/api/o/{world.a.slug}/people/{created['id']}"
    refused = await client.delete(f"{url}/emails/{created['emails'][0]['id']}")
    assert refused.json()["error"]["code"] == "person_needs_name_or_email"


async def test_status_and_company_changes_are_history_with_names(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    old_company = await company(client, world.a, "Gamla Arbetsgivaren AB")
    new_company = await company(client, world.a, "Nordbygge Montage AB")
    created = (await person(client, world.a, company_id=old_company)).json()["person"]
    url = f"/api/o/{world.a.slug}/people/{created['id']}"

    response = await client.patch(
        url,
        json={
            "changes": [
                {"field": "outreach_status", "expected": "not_contacted", "value": "contacted"},
                {"field": "company_id", "expected": old_company, "value": new_company},
            ]
        },
    )

    updated = response.json()["person"]
    assert updated["outreach_status"] == "contacted"
    assert updated["outreach_status_changed_at"] is not None
    assert updated["company"] == {
        "id": new_company,
        "name": "Nordbygge Montage AB",
        "deleted": False,
    }
    timeline = (await client.get(f"/api/o/{world.a.slug}/timeline/person/{created['id']}")).json()
    changes = {
        c["field"]: (c["old"], c["new"])
        for i in timeline["items"]
        if i["kind"] == "history" and i["payload"]["action"] == "updated"
        for c in i["payload"]["changes"]
    }
    assert changes["outreach_status"] == ("not_contacted", "contacted")
    assert changes["company_id"] == (old_company, new_company)
    assert timeline["records"][old_company]["name"] == "Gamla Arbetsgivaren AB"
    assert timeline["records"][new_company]["name"] == "Nordbygge Montage AB"
    entities = (await client.get(f"/api/o/{world.a.slug}/meta/entities")).json()["entities"]
    [meta] = [e for e in entities if e["entity_type"] == "person"]
    assert meta["fields"]["outreach_status"]["option_labels"]["contacted"] == "Kontaktad"


async def test_deleting_the_company_keeps_the_link_and_person_restore_works(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    company_id = await company(client, world.a, "Försvinnande AB")
    created = (await person(client, world.a, company_id=company_id)).json()["person"]
    url = f"/api/o/{world.a.slug}/people/{created['id']}"

    await client.delete(f"/api/o/{world.a.slug}/companies/{company_id}")
    after_company = (await client.get(url)).json()["person"]
    deleted = await client.delete(url)
    restored = await client.post(f"{url}/restore")

    assert after_company["company"] == {
        "id": company_id,
        "name": "Försvinnande AB",
        "deleted": True,
    }
    assert deleted.status_code == 204
    assert restored.json()["person"]["company"]["deleted"] is True
    async with in_context(owner_conn, org_id=world.a.id):
        cur = await owner_conn.execute(
            "select action from record_events where entity_id = %s and action <> 'updated'"
            " order by occurred_at",
            (created["id"],),
        )
        assert [r["action"] for r in await cur.fetchall()] == ["created", "deleted", "restored"]
        cur = await owner_conn.execute(
            "select count(*) as n from audit_log where organization_id = %s"
            " and actor_user_id = %s and action = 'http.request' and route like '%%/people%%'",
            (world.a.id, world.a.member),
        )
        assert (await cur.fetchone() or {})["n"] == 3  # create, delete, restore


async def test_a_deleted_persons_address_points_at_them(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    created = (await person(client, world.a, emails=[{"email": "borta@exempel.test"}])).json()[
        "person"
    ]
    await client.delete(f"/api/o/{world.a.slug}/people/{created['id']}")

    again = await person(client, world.a, emails=[{"email": "Borta@Exempel.test"}])

    assert again.json()["error"]["code"] == "email_taken_deleted"
    assert again.json()["error"]["restore_candidate_id"] == created["id"]
    async with org_tx(make_ctx(world.db, world.a.id, world.a.member)) as conn:
        match = await find_person_by_email(
            conn, make_ctx(world.db, world.a.id, world.a.member), "BORTA@exempel.test"
        )
    assert match is not None and match["deleted"] is True
    async with org_tx(make_ctx(world.db, world.b.id, world.b.member)) as conn:
        assert (
            await find_person_by_email(
                conn, make_ctx(world.db, world.b.id, world.b.member), "borta@exempel.test"
            )
            is None
        )


async def test_a_company_of_another_org_cannot_be_linked(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.b.member)
    company_b = await company(client, world.b, "B-bolaget AB")
    await as_user(app_conn, client, world.a.member)

    response = await person(client, world.a, company_id=company_b)

    assert response.json()["error"] == {
        **response.json()["error"],
        "code": "invalid_field",
        "field": "company_id",
    }
    async with in_context(owner_conn, org_id=world.a.id):
        with pytest.raises(Exception, match="people_company_fkey"):
            async with owner_conn.transaction():
                await owner_conn.execute(
                    "insert into people (organization_id, first_name, company_id, outreach_status)"
                    " values (%s, 'X', %s, 'not_contacted')",
                    (world.a.id, company_b),
                )


async def test_linkedin_phone_and_owner_rules(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)

    ok = await person(
        client,
        world.a,
        linkedin_url="se.linkedin.com/in/asa-oberg",
        mobile_phone="070-174 06 42",
        owner_user_id=str(world.a.admin),
    )
    bad_link = await person(client, world.a, linkedin_url="https://example.com/in/asa")
    async with in_context(owner_conn, org_id=world.a.id):
        await owner_conn.execute(
            "update memberships set status = 'deactivated' where organization_id = %s"
            " and user_id = %s",
            (world.a.id, world.a.admin),
        )
    shown = (await client.get(f"/api/o/{world.a.slug}/people/{ok.json()['person']['id']}")).json()[
        "person"
    ]

    assert shown["linkedin_url"] == "https://se.linkedin.com/in/asa-oberg"
    assert shown["mobile_phone"] == "+46701740642"
    assert shown["mobile_phone_display"] == "070-174 06 42"
    assert shown["owner"]["active"] is False  # shown as "Namn (inaktiv)"
    assert bad_link.json()["error"]["field"] == "linkedin_url"


async def test_a_reader_gets_403_on_every_mutation(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    created = (await person(client, world.a, emails=[{"email": "las@exempel.test"}])).json()[
        "person"
    ]
    tag = (await client.post(f"/api/o/{world.a.slug}/tags", json={"name": "P"})).json()["tag"]
    await as_user(app_conn, client, world.a.reader)
    url = f"/api/o/{world.a.slug}/people/{created['id']}"
    email_url = f"{url}/emails/{created['emails'][0]['id']}"

    responses = [
        await person(client, world.a),
        await client.patch(
            url, json={"changes": [{"field": "job_title", "expected": None, "value": "X"}]}
        ),
        await client.delete(url),
        await client.post(f"{url}/restore"),
        await client.post(f"{url}/emails", json={"email": "ny@exempel.test"}),
        await client.patch(email_url, json={"label": "work"}),
        await client.delete(email_url),
        await client.post(f"{url}/tags", json={"tag_id": tag["id"]}),
        await client.delete(f"{url}/tags/{tag['id']}"),
    ]

    assert [r.status_code for r in responses] == [403] * 9
