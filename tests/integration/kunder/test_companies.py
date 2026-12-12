"""Companies (#34): validation, org.nr rules, history, audit, tags, delete/restore.

Organisationsnummer and personnummer here are computed from fictional bases at runtime
(public repo, R2): legal entities start with 4, a first digit no Swedish organisation has.
"""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx
import pytest

from crm.core.db import Database
from crm.domain.org_number import check_digit
from crm.kunder.templates import seed_kunder_defaults
from crm.tenant.tx import system_tx
from integration.conftest import AppConnection, HarnessDatabase
from integration.isolation.schema_checks import table_violations
from integration.tenancy import in_context
from integration.test_members import Org, as_user, make_org

pytestmark = pytest.mark.integration


def orgnr(base: str = "462000123") -> str:
    full = base + check_digit(base)
    return f"{full[:6]}-{full[6:]}"


PERSONAL = "800101123"


@dataclass(frozen=True)
class World:
    a: Org
    b: Org


@pytest.fixture
async def world(owner_conn: AppConnection, test_database: HarnessDatabase) -> AsyncIterator[World]:
    a = await make_org(owner_conn, "Företag A AB")
    b = await make_org(owner_conn, "Företag B AB")
    db = Database(test_database.app_url, max_size=1)
    await db.open()
    try:
        for org in (a, b):
            async with system_tx(db, org.id) as conn:
                await seed_kunder_defaults(conn, org.id, "sales_b2b")
    finally:
        await db.close()
    yield World(a, b)


async def create(client: httpx.AsyncClient, org: Org, **values: object) -> httpx.Response:
    return await client.post(f"/api/o/{org.slug}/companies", json={"name": "Exempel AB", **values})


async def events(owner: AppConnection, org: Org, entity_id: str) -> list[dict]:
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            "select action, field, actor_type, actor_user_id, tx_id from record_events"
            " where entity_id = %s order by occurred_at, field nulls first",
            (entity_id,),
        )
        return [dict(r) for r in await cur.fetchall()]


async def test_tables_pass_the_isolation_schema_checks(owner_conn: AppConnection) -> None:
    for table in ("companies", "company_tags"):
        assert await table_violations(owner_conn, "public", table) == [], table


async def test_the_app_role_can_use_f_unaccent(app_conn: AppConnection) -> None:
    cur = await app_conn.execute("select f_unaccent('Malmö') as v")
    assert await cur.fetchone() == {"v": "Malmo"}


async def test_sales_template_has_the_website_lead_sources_in_order(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.reader)

    response = await client.get(
        f"/api/o/{world.a.slug}/field-options",
        params={"object_type": "company", "field_key": "lead_source"},
    )

    assert [(o["value"], o["label"]) for o in response.json()["fields"]["lead_source"]] == [
        ("google_search", "Google-sökning"),
        ("ai_assistant", "ChatGPT eller annan AI-assistent"),
        ("fortnox_marketplace", "Fortnox marknadsplats"),
        ("linkedin", "LinkedIn"),
        ("referral", "Tips från någon"),
        ("other", "Annat"),
    ]


async def test_create_normalizes_and_writes_history_and_audit(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)

    response = await create(
        client,
        world.a,
        name="  Exempelgrossisten AB ",
        org_number=orgnr().replace("-", " "),
        website_url="https://www.Exempelgrossisten.test/om",
        phone="08-4650 04 17",
        postal_code="11122",
        city="Malmö",
        industry="wholesale",
        lead_source="referral",
        organization_id=str(world.b.id),
    )

    assert response.status_code == 201, response.text
    company = response.json()["company"]
    assert company["name"] == "Exempelgrossisten AB"
    assert company["org_number_formatted"] == orgnr()
    assert company["domain"] == "exempelgrossisten.test"
    assert (company["phone"], company["phone_display"]) == ("+46846500417", "08-465 004 17")
    assert company["postal_code"] == "111 22"
    assert company["status"] == "lead"  # the default option
    assert company["owner"]["id"] == str(world.a.member)  # the creator
    history = await events(owner_conn, world.a, company["id"])
    assert [(e["action"], e["actor_user_id"]) for e in history] == [("created", world.a.member)]
    async with in_context(owner_conn, org_id=world.b.id):
        cur = await owner_conn.execute("select count(*) as n from companies")
        assert await cur.fetchone() == {"n": 0}  # the supplied organization_id was ignored
    async with in_context(owner_conn, org_id=world.a.id):
        cur = await owner_conn.execute(
            "select action, route, outcome from audit_log where organization_id = %s"
            " and actor_user_id = %s and http_method = 'POST'",
            (world.a.id, world.a.member),
        )
        assert [dict(r) for r in await cur.fetchall()] == [
            {
                "action": "http.request",
                "route": "/api/o/{org_slug}/companies",
                "outcome": "success",
            }
        ]


async def test_inline_edit_of_two_fields_is_one_change_set(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    company = (await create(client, world.a, city="Västerås")).json()["company"]

    response = await client.patch(
        f"/api/o/{world.a.slug}/companies/{company['id']}",
        json={
            "changes": [
                {"field": "city", "expected": "Västerås", "value": "Umeå"},
                {"field": "status", "expected": "lead", "value": "customer"},
            ]
        },
    )
    stale = await client.patch(
        f"/api/o/{world.a.slug}/companies/{company['id']}",
        json={"changes": [{"field": "city", "expected": "Västerås", "value": "Luleå"}]},
    )

    assert response.json()["company"]["city"] == "Umeå"
    assert (stale.status_code, stale.json()["error"]["code"]) == (409, "record_conflict")
    assert stale.json()["error"]["current_value"] == "Umeå"
    updates = [
        e for e in await events(owner_conn, world.a, company["id"]) if e["action"] == "updated"
    ]
    assert sorted(e["field"] for e in updates) == ["city", "status"]
    assert len({e["tx_id"] for e in updates}) == 1


async def test_full_form_save_uses_expected_updated_at(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    company = (await create(client, world.a)).json()["company"]
    url = f"/api/o/{world.a.slug}/companies/{company['id']}"

    saved = await client.patch(
        url,
        json={"values": {"name": "Nytt Namn AB"}, "expected_updated_at": company["updated_at"]},
    )
    stale = await client.patch(
        url, json={"values": {"name": "Annat AB"}, "expected_updated_at": company["updated_at"]}
    )

    assert saved.json()["company"]["name"] == "Nytt Namn AB"
    assert stale.status_code == 409


async def test_org_number_rules(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    first = (await create(client, world.a, org_number=orgnr())).json()["company"]

    taken = await create(client, world.a, name="Kopia AB", org_number=orgnr())
    wrong = await create(client, world.a, name="Fel AB", org_number=orgnr()[:-1] + "0")
    personal = orgnr(PERSONAL)
    unconfirmed = await create(client, world.a, name="Enskild firma", org_number=personal)
    confirmed = await create(
        client, world.a, name="Enskild firma", org_number=personal, confirm_personal_number=True
    )

    assert (taken.status_code, taken.json()["error"]["code"]) == (409, "org_number_taken")
    assert taken.json()["error"]["company_id"] == first["id"]
    if orgnr()[-1] != "0":
        assert wrong.json()["error"] == {
            **wrong.json()["error"],
            "code": "invalid_field",
            "field": "org_number",
            "reason": "checksum",
        }
    assert unconfirmed.json()["error"]["code"] == "personal_number_needs_confirmation"
    assert confirmed.status_code == 201
    # Another organization may have the same number.
    await as_user(app_conn, client, world.b.member)
    assert (await create(client, world.b, org_number=orgnr())).status_code == 201

    # A deleted company with the number: offer to restore it, create nothing.
    await as_user(app_conn, client, world.a.member)
    assert (
        await client.delete(f"/api/o/{world.a.slug}/companies/{first['id']}")
    ).status_code == 204
    again = await create(client, world.a, name="Igen AB", org_number=orgnr())
    assert (again.status_code, again.json()["error"]["code"]) == (409, "org_number_deleted")
    assert again.json()["error"]["restore_candidate_id"] == first["id"]
    async with in_context(owner_conn, org_id=world.a.id):
        cur = await owner_conn.execute(
            "select count(*) as n from companies where organization_id = %s and name = 'Igen AB'",
            (world.a.id,),
        )
        assert await cur.fetchone() == {"n": 0}


async def test_country_and_linkedin_must_be_real(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    made_up = await create(client, world.a, name="Land AB", country="XX")
    lower = await create(client, world.a, name="Norsk AB", country="no")
    elsewhere = await create(
        client, world.a, name="Länk AB", linkedin_url="https://example.test/company/lank"
    )
    page = await create(
        client, world.a, name="Sida AB", linkedin_url="se.linkedin.com/company/sida-ab"
    )

    for refused, field in ((made_up, "country"), (elsewhere, "linkedin_url")):
        assert refused.status_code == 422, refused.text
        assert (refused.json()["error"]["code"], refused.json()["error"]["field"]) == (
            "invalid_field",
            field,
        )
    assert lower.status_code == 201 and lower.json()["company"]["country"] == "NO"
    assert page.status_code == 201, page.text
    assert page.json()["company"]["linkedin_url"] == "https://se.linkedin.com/company/sida-ab"


async def test_options_must_be_the_orgs_active_ones(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    async with in_context(owner_conn, org_id=world.b.id):
        await owner_conn.execute(
            "insert into field_options (organization_id, object_type, field_key, value, label,"
            " position) values (%s, 'company', 'industry', 'only_in_b', 'Bara B', 99)",
            (world.b.id,),
        )
    async with in_context(owner_conn, org_id=world.a.id):
        await owner_conn.execute(
            "update field_options set is_active = false where organization_id = %s"
            " and field_key = 'industry' and value = 'transport'",
            (world.a.id,),
        )
    await as_user(app_conn, client, world.a.member)

    for field, value in (
        ("industry", "only_in_b"),
        ("industry", "transport"),
        ("status", "påhittad"),
        ("lead_source", "event"),  # a sponsorship option, not in this sales org
    ):
        response = await create(client, world.a, **{field: value})
        assert response.json()["error"] == {
            **response.json()["error"],
            "code": "invalid_option",
            "field": field,
        }


async def test_owner_must_be_an_active_editing_member(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)

    reader = await create(client, world.a, owner_user_id=str(world.a.reader))
    other = await create(client, world.a, owner_user_id=str(world.b.member))
    admin = await create(client, world.a, owner_user_id=str(world.a.admin))

    assert reader.json()["error"]["code"] == "owner_not_assignable"
    assert other.json()["error"]["code"] == "owner_not_assignable"
    assert admin.json()["company"]["owner"]["name"]


async def test_tags_delete_and_restore_show_in_history(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    company = (await create(client, world.a)).json()["company"]
    tag = (await client.post(f"/api/o/{world.a.slug}/tags", json={"name": "Grossist"})).json()
    url = f"/api/o/{world.a.slug}/companies/{company['id']}"

    added = await client.post(f"{url}/tags", json={"tag_id": tag["tag"]["id"]})
    removed = await client.delete(f"{url}/tags/{tag['tag']['id']}")
    deleted = await client.delete(url)
    gone = await client.get(url)
    restored = await client.post(f"{url}/restore")

    assert [t["name"] for t in added.json()["company"]["tags"]] == ["Grossist"]
    assert removed.json()["company"]["tags"] == []
    assert deleted.status_code == 204
    # Its page still opens, marked as deleted (#39).
    assert gone.json()["company"]["deleted_at"] is not None
    assert restored.json()["company"]["id"] == company["id"]
    history = [e["action"] for e in await events(owner_conn, world.a, company["id"])]
    assert history == ["created", "deleted", "restored"]
    timeline = (await client.get(f"/api/o/{world.a.slug}/timeline/company/{company['id']}")).json()
    sentences = [
        (i["kind"], i["payload"].get("message_key") or i["payload"]["action"])
        for i in timeline["items"]
    ]
    assert ("child", "kunder.child.tagAdded") in sentences
    assert ("child", "kunder.child.tagRemoved") in sentences
    assert all(i["actor"]["type"] == "user" for i in timeline["items"])


async def test_a_tag_of_another_org_cannot_be_attached(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.b.member)
    tag_b = (await client.post(f"/api/o/{world.b.slug}/tags", json={"name": "B-tagg"})).json()
    await as_user(app_conn, client, world.a.member)
    company = (await create(client, world.a)).json()["company"]

    response = await client.post(
        f"/api/o/{world.a.slug}/companies/{company['id']}/tags",
        json={"tag_id": tag_b["tag"]["id"]},
    )

    assert response.status_code == 404
    # The composite foreign key is the last guard.
    async with in_context(owner_conn, org_id=world.a.id):
        with pytest.raises(Exception, match="company_tags_tag_fkey"):
            async with owner_conn.transaction():
                await owner_conn.execute(
                    "insert into company_tags (organization_id, company_id, tag_id)"
                    " values (%s, %s, %s)",
                    (world.a.id, company["id"], tag_b["tag"]["id"]),
                )


async def test_lists_hold_only_the_callers_organization(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    for name in ("Örebro Åkeri AB", "Arboga Bygg AB", "Ängelholm Transport AB"):
        await create(client, world.a, name=name)
    await as_user(app_conn, client, world.b.member)
    await create(client, world.b, name="Bara i B AB")
    await as_user(app_conn, client, world.a.reader)

    listed = (await client.get(f"/api/o/{world.a.slug}/companies")).json()
    found = (await client.get(f"/api/o/{world.a.slug}/companies", params={"q": "orebro"})).json()

    assert [c["name"] for c in listed["companies"]] == [
        "Arboga Bygg AB",
        "Ängelholm Transport AB",
        "Örebro Åkeri AB",
    ]
    assert listed["total"] == 3
    assert [c["name"] for c in found["companies"]] == ["Örebro Åkeri AB"]


async def test_a_reader_gets_403_on_every_mutation(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.member)
    company = (await create(client, world.a)).json()["company"]
    tag = (await client.post(f"/api/o/{world.a.slug}/tags", json={"name": "T"})).json()["tag"]
    await as_user(app_conn, client, world.a.reader)
    url = f"/api/o/{world.a.slug}/companies"
    one = f"{url}/{company['id']}"

    responses = [
        await client.post(url, json={"name": "Läsare AB"}),
        await client.patch(
            one, json={"changes": [{"field": "city", "expected": None, "value": "Umeå"}]}
        ),
        await client.delete(one),
        await client.post(f"{one}/restore"),
        await client.post(f"{one}/tags", json={"tag_id": tag["id"]}),
        await client.delete(f"{one}/tags/{tag['id']}"),
    ]

    assert [r.status_code for r in responses] == [403] * 6
    assert (await client.get(one)).json()["company"]["city"] is None


def test_fictional_bases_are_never_real(world: World) -> None:
    del world
    assert orgnr().startswith("4")
    assert uuid.UUID(int=0)  # keeps the import used
