"""The email template API against Postgres (#72): create, edit, history, soft delete and
restore, duplicate, preview, defaults, optimistic concurrency, permissions and isolation
between two organizations."""

import asyncio
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import httpx
import psycopg
import pytest
from fastapi import FastAPI

from crm.core.config import get_settings
from crm.main import create_app
from crm.security.csrf import CSRF_HEADER

from .conftest import AppConnection, HarnessDatabase
from .tenancy import add_member, create_org, create_user, in_context, sign_in

pytestmark = pytest.mark.integration

TEMPLATE = {
    "name": "Första kontakt",
    "purpose": "outreach",
    "subject": "Hej {kontakt.fornamn|där}",
    "body": "Hej {kontakt.fornamn},\n\nVi på {organisation.namn} …",
}


@pytest.fixture
def make_app(test_database: HarnessDatabase, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Any]:
    monkeypatch.setenv("DATABASE_URL", test_database.app_url)
    get_settings.cache_clear()

    @asynccontextmanager
    async def factory() -> AsyncIterator[FastAPI]:
        application = create_app()
        async with application.router.lifespan_context(application):
            yield application

    return factory


@pytest.fixture
async def world(owner_conn: AppConnection) -> dict[str, Any]:
    slug_a, slug_b = f"a-{uuid.uuid4().hex[:8]}", f"b-{uuid.uuid4().hex[:8]}"
    org_a = await create_org(owner_conn, "Mall A AB", slug_a)
    org_b = await create_org(owner_conn, "Mall B AB", slug_b)
    member, other, reader, member_b = [await create_user(owner_conn) for _ in range(4)]
    await add_member(owner_conn, org_a, member)
    await add_member(owner_conn, org_a, other)
    await add_member(owner_conn, org_a, reader, role="read_only")
    await add_member(owner_conn, org_b, member_b)
    await owner_conn.execute(
        "update users set display_name = 'Karin Söderberg' where id = %s", (other,)
    )
    return {
        "a": (org_a, slug_a),
        "b": (org_b, slug_b),
        "member": member,
        "other": other,
        "reader": reader,
        "member_b": member_b,
    }


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        headers={**CSRF_HEADER, "Origin": app.state.settings.app_base_url},
    )


@asynccontextmanager
async def signed_in(
    make_app: Callable[..., Any], app_conn: AppConnection, user: uuid.UUID
) -> AsyncIterator[httpx.AsyncClient]:
    async with make_app() as app, _client(app) as client:
        await sign_in(app_conn, client, user)
        yield client


async def _create(client: httpx.AsyncClient, slug: str, **values: Any) -> dict[str, Any]:
    response = await client.post(f"/api/o/{slug}/email-templates", json={**TEMPLATE, **values})
    assert response.status_code == 201, response.text
    return response.json()["template"]


async def _person(owner_conn: AppConnection, org: uuid.UUID) -> uuid.UUID:
    async with in_context(owner_conn, org_id=org):
        cur = await owner_conn.execute(
            "insert into companies (organization_id, name, status)"
            " values (%s, 'Ängsbacka AB', 'lead') returning id",
            (org,),
        )
        company = (await cur.fetchone())["id"]
        cur = await owner_conn.execute(
            "insert into people (organization_id, first_name, last_name, company_id,"
            " outreach_status) values (%s, 'Åsa', 'Öberg', %s, 'not_contacted') returning id",
            (org, company),
        )
        return (await cur.fetchone())["id"]


async def test_create_edit_and_history(
    make_app: Callable[..., Any], world: dict[str, Any], app_conn: AppConnection
) -> None:
    _, slug = world["a"]
    async with signed_in(make_app, app_conn, world["member"]) as client:
        created = await _create(client, slug)
        assert created["language"] == "sv" and created["is_default"] is False
        response = await client.patch(
            f"/api/o/{slug}/email-templates/{created['id']}",
            json={
                "subject": "Hej igen {kontakt.fornamn}",
                "body": "Ny text",
                "expected_updated_at": created["updated_at"],
            },
        )
        assert response.status_code == 200, response.text
        history = await client.get(f"/api/o/{slug}/email-templates/{created['id']}/history")
        assert history.status_code == 200
        changes = {
            change["field"]: (change["old"], change["new"])
            for item in history.json()["items"]
            if item["kind"] == "history"
            for change in item["payload"].get("changes", [])
        }
        actors = {item["actor"]["user_id"] for item in history.json()["items"]}
    assert changes["subject"] == ("Hej {kontakt.fornamn|där}", "Hej igen {kontakt.fornamn}")
    assert changes["body"][1] == "Ny text"
    assert str(world["member"]) in actors


async def test_unknown_variables_are_rejected_on_save_and_reported_in_preview(
    make_app: Callable[..., Any], world: dict[str, Any], app_conn: AppConnection
) -> None:
    _, slug = world["a"]
    async with signed_in(make_app, app_conn, world["member"]) as client:
        saved = await client.post(
            f"/api/o/{slug}/email-templates", json={**TEMPLATE, "body": "Hej {kontakt.fornman}"}
        )
        preview = await client.post(
            f"/api/o/{slug}/email-templates/preview",
            json={"subject": "", "body": "Hej {kontakt.fornman}"},
        )
    assert saved.status_code == 422
    error = saved.json()["error"]
    assert (error["code"], error["key"], error["suggestion"]) == (
        "unknown_variable",
        "kontakt.fornman",
        "kontakt.fornamn",
    )
    assert preview.status_code == 200
    assert preview.json()["unknown"] == [
        {"key": "kontakt.fornman", "suggestion": "kontakt.fornamn", "part": "body", "position": 4}
    ]


async def test_preview_with_the_sample_and_with_an_own_contact(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
) -> None:
    (org_a, slug), (org_b, _) = world["a"], world["b"]
    own, foreign = await _person(owner_conn, org_a), await _person(owner_conn, org_b)
    body = {"subject": "Till {foretag.namn}", "body": "Hej {kontakt.fornamn}, {affar.namn|}"}
    async with signed_in(make_app, app_conn, world["member"]) as client:
        sample = (await client.post(f"/api/o/{slug}/email-templates/preview", json=body)).json()
        mine = await client.post(
            f"/api/o/{slug}/email-templates/preview", json={**body, "contact_id": str(own)}
        )
        theirs = await client.post(
            f"/api/o/{slug}/email-templates/preview", json={**body, "contact_id": str(foreign)}
        )
    assert sample["subject"] == "Till Exempelbolaget AB"
    assert sample["body_text"].startswith("Hej Exempel,")
    assert mine.status_code == 200
    assert mine.json()["subject"] == "Till Ängsbacka AB"
    assert mine.json()["body_html"] == "<p>Hej Åsa, </p>"
    assert mine.json()["missing"] == ["affar.namn"]
    assert theirs.status_code == 404


async def test_one_default_per_purpose_attempt_and_language(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
) -> None:
    org_a, slug = world["a"]
    async with signed_in(make_app, app_conn, world["member"]) as client:
        first = await _create(client, slug, is_default=True)
        english = await _create(client, slug, is_default=True, language="en")
        second = await _create(client, slug, name="Andra", is_default=True)
        listed = (await client.get(f"/api/o/{slug}/email-templates?purpose=outreach")).json()
    defaults = {t["id"]: t["is_default"] for t in listed["templates"]}
    assert defaults == {first["id"]: False, english["id"]: True, second["id"]: True}
    # The database itself refuses a second default.
    with pytest.raises(psycopg.errors.UniqueViolation):
        async with in_context(owner_conn, org_id=org_a):
            await owner_conn.execute(
                "update email_templates set is_default = true where id = %s", (first["id"],)
            )


async def test_soft_delete_restore_and_duplicate(
    make_app: Callable[..., Any], world: dict[str, Any], app_conn: AppConnection
) -> None:
    _, slug = world["a"]
    async with signed_in(make_app, app_conn, world["member"]) as client:
        created = await _create(client, slug, is_default=True)
        copy = await client.post(f"/api/o/{slug}/email-templates/{created['id']}/duplicate")
        assert copy.status_code == 201
        assert copy.json()["template"]["name"] == "Första kontakt (kopia)"
        assert copy.json()["template"]["is_default"] is False
        deleted = await client.delete(f"/api/o/{slug}/email-templates/{created['id']}")
        assert deleted.status_code == 204
        live = (await client.get(f"/api/o/{slug}/email-templates")).json()["templates"]
        everything = (
            await client.get(f"/api/o/{slug}/email-templates?include_deleted=true")
        ).json()["templates"]
        assert created["id"] not in {t["id"] for t in live}
        assert created["id"] in {t["id"] for t in everything}
        assert (await client.get(f"/api/o/{slug}/email-templates/{created['id']}")).status_code == (
            404
        )
        restored = await client.post(f"/api/o/{slug}/email-templates/{created['id']}/restore")
        assert restored.status_code == 200 and restored.json()["template"]["deleted_at"] is None
        history = await client.get(f"/api/o/{slug}/email-templates/{created['id']}/history")
    actions = [item["payload"].get("action") for item in history.json()["items"]]
    assert "restored" in actions and "deleted" in actions


async def test_the_second_of_two_concurrent_saves_gets_409(
    make_app: Callable[..., Any], world: dict[str, Any], app_conn: AppConnection
) -> None:
    _, slug = world["a"]
    async with signed_in(make_app, app_conn, world["member"]) as client:
        created = await _create(client, slug)
    url = f"/api/o/{slug}/email-templates/{created['id']}"
    async with (
        signed_in(make_app, app_conn, world["other"]) as karin,
        signed_in(make_app, app_conn, world["member"]) as me,
    ):
        first = await karin.patch(
            url, json={"body": "Karins text", "expected_updated_at": created["updated_at"]}
        )
        second = await me.patch(
            url, json={"body": "Min text", "expected_updated_at": created["updated_at"]}
        )
        current = (await me.get(url)).json()["template"]
    assert first.status_code == 200
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "stale_write"
    assert second.json()["error"]["updated_by_name"] == "Karin Söderberg"
    assert current["body"] == "Karins text"


async def test_truly_concurrent_saves_lose_nothing(
    make_app: Callable[..., Any], world: dict[str, Any], app_conn: AppConnection
) -> None:
    _, slug = world["a"]
    async with signed_in(make_app, app_conn, world["member"]) as client:
        created = await _create(client, slug)
        url = f"/api/o/{slug}/email-templates/{created['id']}"
        results = await asyncio.gather(
            *(
                client.patch(url, json={"body": text, "expected_updated_at": created["updated_at"]})
                for text in ("Version A", "Version B")
            )
        )
        current = (await client.get(url)).json()["template"]
    statuses = sorted(r.status_code for r in results)
    assert statuses == [200, 409]
    winner = next(r for r in results if r.status_code == 200).json()["template"]["body"]
    assert current["body"] == winner


async def test_read_only_members_get_403_on_every_write(
    make_app: Callable[..., Any], world: dict[str, Any], app_conn: AppConnection
) -> None:
    _, slug = world["a"]
    async with signed_in(make_app, app_conn, world["member"]) as client:
        created = await _create(client, slug)
    base = f"/api/o/{slug}/email-templates"
    async with signed_in(make_app, app_conn, world["reader"]) as reader:
        assert (await reader.get(base)).status_code == 200
        assert (await reader.post(f"{base}/preview", json={"body": "x"})).status_code == 200
        writes = [
            await reader.post(base, json=TEMPLATE),
            await reader.patch(
                f"{base}/{created['id']}",
                json={"body": "x", "expected_updated_at": created["updated_at"]},
            ),
            await reader.delete(f"{base}/{created['id']}"),
            await reader.post(f"{base}/{created['id']}/restore"),
            await reader.post(f"{base}/{created['id']}/duplicate"),
        ]
    assert [w.status_code for w in writes] == [403] * 5


async def test_another_organizations_templates_are_not_found(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
) -> None:
    (org_a, slug_a), (_, slug_b) = world["a"], world["b"]
    async with signed_in(make_app, app_conn, world["member_b"]) as client:
        theirs = await _create(client, slug_b, name="B:s mall")
    url = f"/api/o/{slug_a}/email-templates/{theirs['id']}"
    async with signed_in(make_app, app_conn, world["member"]) as client:
        listed = (await client.get(f"/api/o/{slug_a}/email-templates")).json()["templates"]
        responses = [
            await client.get(url),
            await client.patch(
                url, json={"body": "x", "expected_updated_at": theirs["updated_at"]}
            ),
            await client.delete(url),
            await client.post(f"{url}/restore"),
            await client.post(f"{url}/duplicate"),
            await client.get(f"{url}/history"),
        ]
    assert theirs["id"] not in {t["id"] for t in listed}
    assert [r.status_code for r in responses] == [404] * 6
    async with in_context(app_conn, org_id=org_a):
        cur = await app_conn.execute("select organization_id from email_templates")
        assert {r["organization_id"] for r in await cur.fetchall()} <= {org_a}
