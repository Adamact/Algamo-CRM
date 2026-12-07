"""Follow-up templates (#92) against Postgres: the six defaults of a new organization and
of the migration, the choice of template per attempt and language, the follow-up
variables, the attempt number rules, and history and audit of template changes. All
names and addresses are fictional."""

import re
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
from fastapi import FastAPI

from crm.core.config import get_settings
from crm.core.db import Database
from crm.follow_ups.templates import (
    DEFAULT_TEMPLATES,
    builtin_template,
    pick_follow_up_template,
    seed_default_templates,
)
from crm.mail.templates import render_template
from crm.mail.templates.variables import TemplateValues, variables
from crm.main import create_app
from crm.security.csrf import CSRF_HEADER
from crm.tenant.org_creation import NewOrganization, create_organization
from integration.conftest import AppConnection, HarnessDatabase
from integration.tenancy import add_member, create_org, create_user, in_context, sign_in

pytestmark = pytest.mark.integration

MIGRATIONS = Path(__file__).resolve().parents[3] / "migrations"
VARIABLE = re.compile(r"\{([^{}|]+)(?:\|[^{}]*)?\}")


def _migration() -> str:
    (path,) = MIGRATIONS.glob("*_follow_up_templates.sql")
    return path.read_text(encoding="utf-8")


@pytest.fixture
async def db(test_database: HarnessDatabase) -> AsyncIterator[Database]:
    database = Database(test_database.app_url, max_size=2)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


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


@asynccontextmanager
async def signed_in(
    make_app: Callable[..., Any], app_conn: AppConnection, user: uuid.UUID
) -> AsyncIterator[httpx.AsyncClient]:
    async with make_app() as app:
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={**CSRF_HEADER, "Origin": app.state.settings.app_base_url},
        )
        async with client:
            await sign_in(app_conn, client, user)
            yield client


async def _templates(conn: AppConnection, org: uuid.UUID) -> list[dict[str, Any]]:
    async with in_context(conn, org_id=org):
        cur = await conn.execute(
            "select * from email_templates where organization_id = %s and purpose = 'follow_up'"
            " and deleted_at is null order by language desc, attempt_number",
            (org,),
        )
        return list(await cur.fetchall())


def _shape(rows: list[dict[str, Any]]) -> set[tuple[Any, ...]]:
    return {
        (r["name"], r["attempt_number"], r["language"], r["subject"], r["body"], r["is_default"])
        for r in rows
    }


EXPECTED = {
    (t.name, t.attempt_number, t.language, t.subject, t.body, True) for t in DEFAULT_TEMPLATES
}


def test_the_defaults_are_neutral_and_use_only_known_variables() -> None:
    assert {(t.attempt_number, t.language) for t in DEFAULT_TEMPLATES} == {
        (n, lang) for n in (1, 2, 3) for lang in ("sv", "en")
    }
    assert [t.name for t in DEFAULT_TEMPLATES if t.language == "sv"] == [
        "Uppföljning 1",
        "Uppföljning 2",
        "Sista uppföljning",
    ]
    keys = set(variables())
    for template in DEFAULT_TEMPLATES:
        text = template.subject + template.body
        assert "@" not in text and "http" not in text  # no addresses or links (R2)
        used = set(VARIABLE.findall(text))
        assert used <= keys, used - keys
        # Only variables, no names: the greeting is the contact's, the signature the sender's.
        assert "{kontakt.fornamn}" in template.body and "{avsandare.namn}" in template.body


async def test_a_new_organization_starts_with_the_six_defaults(
    db: Database, owner_conn: AppConnection
) -> None:
    created = await create_organization(
        db,
        NewOrganization(
            name="Mallstart Exempel AB",
            slug=f"mall-{uuid.uuid4().hex[:10]}",
            owner_email="agare@example.com",
        ),
        admin_user_id=None,
    )
    rows = await _templates(owner_conn, created.id)
    assert len(rows) == 6
    assert _shape(rows) == EXPECTED
    # Seeding again (a repeated hook) adds nothing.
    async with in_context(owner_conn, org_id=created.id):
        assert await seed_default_templates(owner_conn, created.id) == 0
    assert len(await _templates(owner_conn, created.id)) == 6


async def test_the_migration_gives_existing_organizations_the_same_six(
    owner_conn: AppConnection,
) -> None:
    empty = await create_org(owner_conn, "Gammal Exempel AB")
    has_own = await create_org(owner_conn, "Egen Mall Exempel AB")
    async with in_context(owner_conn, org_id=has_own):
        await owner_conn.execute(
            "insert into email_templates (organization_id, name, purpose, subject, body)"
            " values (%s, 'Vår uppföljning', 'follow_up', 'Hej igen', 'Hej {kontakt.fornamn}')",
            (has_own,),
        )
    # The migration's data step, for these two organizations only (the test database is
    # shared with other tests).
    script = _migration()
    start = script.index("do $$")
    step = script[start : script.index("$$;", start) + 3]
    loop = "for org in select o.id from organizations o order by o.id loop"
    assert loop in step
    only = step.replace(
        loop,
        "for org in select o.id from organizations o where o.id::text"
        " = any(string_to_array(current_setting('crm_test.orgs'), ',')) order by o.id loop",
    )
    for _ in range(2):  # twice: the second run adds nothing
        async with owner_conn.transaction():
            await owner_conn.execute(
                "select set_config('crm_test.orgs', %s, true)", (f"{empty},{has_own}",)
            )
            await owner_conn.execute(only.encode())

    rows = await _templates(owner_conn, empty)
    assert len(rows) == 6 and _shape(rows) == EXPECTED
    assert [r["name"] for r in await _templates(owner_conn, has_own)] == ["Vår uppföljning"]
    async with in_context(owner_conn, org_id=empty):
        cur = await owner_conn.execute(
            "select actor_type, count(*) as n from record_events where organization_id = %s"
            " and entity_type = 'email_template' and action = 'created' group by actor_type",
            (empty,),
        )
        assert [(r["actor_type"], r["n"]) for r in await cur.fetchall()] == [("system", 6)]


class _Rollback(Exception):
    """Ends a test transaction that changed the schema, so nothing of it is kept."""


async def test_the_migration_clears_attempt_numbers_the_old_api_allowed(
    owner_conn: AppConnection,
) -> None:
    """Rows saved before #92 (1 to 20 on any purpose) pass the new checks after the data
    step, so they can still be edited and soft-deleted; a default that would collide with
    another default for every attempt stops being the default."""
    org = await create_org(owner_conn, "Äldre Mallar Exempel AB")
    script = _migration()
    start = script.index("do $$")
    step = script[start : script.index("$$;", start) + 3]
    checks = script[script.index("-- 3. The checks") :]
    only = step.replace(
        "for org in select o.id from organizations o order by o.id loop",
        "for org in select o.id from organizations o where o.id = %s loop",
    )
    insert = (
        "insert into email_templates (organization_id, name, purpose, attempt_number,"
        " language, subject, body, is_default) values (%s, %s, %s, %s, 'sv', 'Ämne', 'Hej', %s)"
        " returning id"
    )

    async def add(name: str, purpose: str, attempt: int | None, default: bool) -> uuid.UUID:
        cur = await owner_conn.execute(insert, (org, name, purpose, attempt, default))
        row = await cur.fetchone()
        assert row is not None
        found: uuid.UUID = row["id"]
        return found

    with pytest.raises(_Rollback):
        async with owner_conn.transaction():
            await owner_conn.execute(
                "alter table email_templates drop constraint email_templates_attempt_number,"
                " drop constraint email_templates_attempt_only_follow_up"
            )
            async with in_context(owner_conn, org_id=org):
                generic = await add("Alla", "outreach", None, True)
                second = await add("Utskick 2", "outreach", 2, True)
                plain = await add("Utskick 4", "outreach", 4, False)
                far = await add("Uppföljning 15", "follow_up", 15, True)
            await owner_conn.execute(only.replace("%s", f"'{org}'").encode())
            await owner_conn.execute(checks.encode())  # validates every row

            async with in_context(owner_conn, org_id=org):
                cur = await owner_conn.execute(
                    "select id, attempt_number, is_default from email_templates"
                    " where organization_id = %s and id = any(%s)",
                    (org, [generic, second, plain, far]),
                )
                rows = {r["id"]: r for r in await cur.fetchall()}
            assert all(r["attempt_number"] is None for r in rows.values())
            # The default for every attempt stays; the one that would collide steps down.
            assert rows[generic]["is_default"] and not rows[second]["is_default"]
            assert not rows[plain]["is_default"]
            assert rows[far]["is_default"]  # no other follow-up default for every attempt
            async with in_context(owner_conn, org_id=org):
                cur = await owner_conn.execute(
                    "select count(*) as n from record_events where organization_id = %s"
                    " and entity_type = 'email_template' and action = 'updated'"
                    " and actor_type = 'system'",
                    (org,),
                )
                changed = await cur.fetchone()
            assert changed is not None and changed["n"] >= 4
            raise _Rollback


async def test_the_database_keeps_attempt_numbers_to_follow_up_templates(
    owner_conn: AppConnection,
) -> None:
    org = await create_org(owner_conn)
    insert = (
        "insert into email_templates (organization_id, name, purpose, attempt_number,"
        " subject, body) values (%s, 'X', %s, %s, 'Hej', 'Hej')"
    )
    for purpose, attempt in (("follow_up", 11), ("follow_up", 0), ("outreach", 1)):
        with pytest.raises(psycopg.errors.CheckViolation):
            async with in_context(owner_conn, org_id=org):
                await owner_conn.execute(insert, (org, purpose, attempt))
    async with in_context(owner_conn, org_id=org):
        await owner_conn.execute(insert, (org, "follow_up", 10))
        await owner_conn.execute(insert, (org, "outreach", None))


async def _add(
    conn: AppConnection,
    org: uuid.UUID,
    name: str,
    attempt: int | None,
    language: str,
    *,
    default: bool = True,
    deleted: bool = False,
) -> uuid.UUID:
    cur = await conn.execute(
        "insert into email_templates (organization_id, name, purpose, attempt_number, language,"
        " subject, body, is_default, deleted_at)"
        " values (%s, %s, 'follow_up', %s, %s, 'Ämne', 'Hej', %s, %s) returning id",
        (org, name, attempt, language, default, datetime.now(UTC) if deleted else None),
    )
    row = await cur.fetchone()
    assert row is not None
    found: uuid.UUID = row["id"]
    return found


async def test_the_template_for_an_attempt_and_a_language(
    owner_conn: AppConnection, app_conn: AppConnection
) -> None:
    org = await create_org(owner_conn, "Val Exempel AB")
    other = await create_org(owner_conn, "Annan Exempel AB")
    async with in_context(owner_conn, org_id=org):
        sv_first = await _add(owner_conn, org, "sv 1", 1, "sv")
        sv_any = await _add(owner_conn, org, "sv alla", None, "sv")
        en_third = await _add(owner_conn, org, "en 3", 3, "en")
        await _add(owner_conn, org, "sv 2 ej standard", 2, "sv", default=False)
        await _add(owner_conn, org, "sv 2 borttagen", 2, "sv", deleted=True)
    async with in_context(owner_conn, org_id=other):
        await _add(owner_conn, other, "annans en 1", 1, "en")
        await _add(owner_conn, other, "annans sv 2", 2, "sv")

    async def pick(attempt: int | None, language: str | None) -> Any:
        async with in_context(app_conn, org_id=org):
            found = await pick_follow_up_template(app_conn, org, attempt, language)
        return found["id"] if found else None

    assert await pick(1, "sv") == sv_first
    # No default of its own for attempt 2: the one for every attempt (not the non-default
    # or the deleted one).
    assert await pick(2, "sv") == sv_any
    assert await pick(None, "sv") == sv_first  # a manual reminder is the first attempt
    assert await pick(3, "en") == en_third
    # Nothing in English for attempt 1: the organization's default language.
    assert await pick(1, "en") == sv_first
    assert await pick(2, "fi") == sv_any
    # No default for attempt 5 in English and none for every attempt there: the
    # organization's language, never the closest earlier attempt ("en 3").
    assert await pick(5, "en") == sv_any
    async with in_context(owner_conn, org_id=org):
        await owner_conn.execute(
            "update email_templates set deleted_at = now() where id = %s", (sv_any,)
        )
    assert await pick(5, "en") is None  # the built-in text, which knows the maximum

    # Only defaults of the organization itself; none at all gives None (the built-in text).
    empty = await create_org(owner_conn, "Tom Exempel AB")
    async with in_context(app_conn, org_id=empty):
        assert await pick_follow_up_template(app_conn, empty, 1, "en") is None
    assert builtin_template(1, 3, "en").name == "Follow-up 1"
    assert builtin_template(2, 3, "sv").name == "Uppföljning 2"
    assert builtin_template(3, 3, "sv").name == "Sista uppföljning"
    assert builtin_template(4, 5, "sv").name == "Uppföljning 2"
    assert builtin_template(7, 5, "xx").name == "Sista uppföljning"


def test_rendering_greets_asa_escapes_html_and_lists_what_is_missing() -> None:
    template = next(t for t in DEFAULT_TEMPLATES if t.language == "sv" and t.attempt_number == 1)
    values = TemplateValues(
        contact={"first_name": "Åsa", "last_name": "Öberg"},
        company={"name": "<Ängsbacka & Co>"},
        sender={"name": "Kim Exempel"},
        organization={"name": "Exempel AB"},
        extra={"language": "sv", "attempt": 1, "last_outreach_date": date(2026, 11, 24)},
    )
    rendered = render_template(template.subject, template.body, values)
    assert rendered.body_text.startswith("Hej Åsa,\n\n")
    assert "mejl från 24 november." in rendered.body_text
    assert rendered.body_text.endswith("Vänliga hälsningar\nKim Exempel")
    assert rendered.missing == ()

    english = render_template(
        "Re: {uppfoljning.senaste_utskick_amne}",
        "Hi {kontakt.fornamn}, {foretag.namn} ({uppfoljning.forsok}), {affar.namn}, "
        "{uppfoljning.senaste_utskick_datum}",
        TemplateValues(
            contact={"first_name": "Åsa", "last_name": "Öberg"},
            company={"name": "<Ängsbacka & Co>"},
            extra={"language": "en", "attempt": 2, "last_outreach_date": date(2026, 11, 24)},
        ),
    )
    assert english.body_text == "Hi Åsa, <Ängsbacka & Co> (2), , 24 November"
    assert "&lt;Ängsbacka &amp; Co&gt;" in english.body_html
    assert "<Ängsbacka" not in english.body_html
    assert english.missing == ("uppfoljning.senaste_utskick_amne", "affar.namn")


@pytest.fixture
async def world(owner_conn: AppConnection) -> dict[str, Any]:
    slug = f"mallar-{uuid.uuid4().hex[:8]}"
    org = await create_org(owner_conn, "Uppföljningsmallar AB", slug)
    member, reader = await create_user(owner_conn), await create_user(owner_conn)
    await add_member(owner_conn, org, member)
    await add_member(owner_conn, org, reader, role="read_only")
    async with in_context(owner_conn, org_id=org, user_id=member):
        cur = await owner_conn.execute(
            "insert into people (organization_id, first_name, last_name, outreach_status)"
            " values (%s, 'Åsa', 'Öberg', 'not_contacted') returning id",
            (org,),
        )
        person = (await cur.fetchone())["id"]
        await owner_conn.execute(
            "insert into outreach_events (organization_id, contact_id, type, channel,"
            " occurred_at, source, subject, created_by_user_id)"
            " values (%s, %s, 'sent', 'email', %s, 'manual', 'Offert våren 2027', %s)",
            (org, person, datetime(2026, 11, 24, 9, 30, tzinfo=UTC), member),
        )
    return {"org": org, "slug": slug, "member": member, "reader": reader, "person": person}


async def test_the_preview_fills_the_follow_up_variables(
    make_app: Callable[..., Any], world: dict[str, Any], app_conn: AppConnection
) -> None:
    body = {
        "subject": "{uppfoljning.senaste_utskick_amne}",
        "body": "Hej {kontakt.fornamn}, mejlet från {uppfoljning.senaste_utskick_datum}"
        " (försök {uppfoljning.forsok})",
    }
    url = f"/api/o/{world['slug']}/email-templates/preview"
    async with signed_in(make_app, app_conn, world["member"]) as client:
        own = await client.post(
            url, json={**body, "contact_id": str(world["person"]), "attempt_number": 2}
        )
        english = await client.post(
            url, json={**body, "contact_id": str(world["person"]), "language": "en"}
        )
        sample = await client.post(url, json=body)
        too_far = await client.post(url, json={**body, "attempt_number": 11})
    assert own.status_code == 200, own.text
    assert own.json()["subject"] == "Offert våren 2027"
    assert own.json()["body_text"] == "Hej Åsa, mejlet från 24 november (försök 2)"
    assert own.json()["missing"] == []
    assert english.json()["body_text"] == "Hej Åsa, mejlet från 24 November (försök 1)"
    assert sample.json()["body_text"] == "Hej Exempel, mejlet från 24 november (försök 1)"
    assert too_far.status_code == 422


async def test_attempt_numbers_are_for_follow_up_templates_from_1_to_10(
    make_app: Callable[..., Any], world: dict[str, Any], app_conn: AppConnection
) -> None:
    url = f"/api/o/{world['slug']}/email-templates"
    template = {"name": "Försök", "subject": "Hej", "body": "Hej {kontakt.fornamn}"}
    async with signed_in(make_app, app_conn, world["member"]) as client:
        outreach = await client.post(
            url, json={**template, "purpose": "outreach", "attempt_number": 2}
        )
        eleven = await client.post(
            url, json={**template, "purpose": "follow_up", "attempt_number": 11}
        )
        ten = await client.post(
            url, json={**template, "purpose": "follow_up", "attempt_number": 10}
        )
        assert ten.status_code == 201, ten.text
        moved = await client.patch(
            f"{url}/{ten.json()['template']['id']}",
            json={
                "purpose": "outreach",
                "expected_updated_at": ten.json()["template"]["updated_at"],
            },
        )
    assert outreach.status_code == 422
    assert outreach.json()["error"]["code"] == "invalid_template"
    assert (outreach.json()["error"]["field"], outreach.json()["error"]["reason"]) == (
        "attempt_number",
        "follow_up_only",
    )
    assert eleven.status_code == 422
    assert ten.json()["template"]["attempt_number"] == 10
    assert moved.status_code == 422
    assert moved.json()["error"]["reason"] == "follow_up_only"


async def test_template_changes_have_history_and_audit(
    make_app: Callable[..., Any],
    world: dict[str, Any],
    app_conn: AppConnection,
    owner_conn: AppConnection,
) -> None:
    slug = world["slug"]
    url = f"/api/o/{slug}/email-templates"
    async with signed_in(make_app, app_conn, world["member"]) as client:
        created = await client.post(
            url,
            json={
                "name": "Uppföljning 2 (vår)",
                "purpose": "follow_up",
                "attempt_number": 2,
                "subject": "Följer upp igen",
                "body": "Hej {kontakt.fornamn}, {uppfoljning.senaste_utskick_datum}",
                "is_default": True,
            },
        )
        assert created.status_code == 201, created.text
        template = created.json()["template"]
        updated = await client.patch(
            f"{url}/{template['id']}",
            json={"subject": "Hör av mig igen", "expected_updated_at": template["updated_at"]},
        )
        assert updated.status_code == 200, updated.text
        assert (await client.delete(f"{url}/{template['id']}")).status_code == 204
        assert (await client.post(f"{url}/{template['id']}/restore")).status_code == 200
        history = await client.get(f"{url}/{template['id']}/history")
    items = history.json()["items"]
    actions = {item["payload"].get("action") for item in items}
    assert {"created", "deleted", "restored"} <= actions
    changes = {
        change["field"]: (change["old"], change["new"])
        for item in items
        if item["kind"] == "history"
        for change in item["payload"].get("changes", [])
    }
    assert changes["subject"] == ("Följer upp igen", "Hör av mig igen")
    assert {item["actor"]["user_id"] for item in items if item.get("actor")} == {
        str(world["member"])
    }
    async with in_context(owner_conn, org_id=world["org"]):
        cur = await owner_conn.execute(
            "select http_method, route, outcome, metadata from audit_log"
            " where organization_id = %s and action = 'http.request' and actor_user_id = %s",
            (world["org"], world["member"]),
        )
        requests = await cur.fetchall()
    base = "/api/o/{org_slug}/email-templates"
    item = base + "/{template_id}"
    assert sorted((r["http_method"], r["route"]) for r in requests) == sorted(
        [
            ("POST", base),
            ("PATCH", item),
            ("DELETE", item),
            ("POST", item + "/restore"),
        ]
    )
    assert {r["outcome"] for r in requests} == {"success"}
    assert {r["metadata"]["path_ids"].get("template_id") for r in requests} == {
        None,
        template["id"],
    }


async def test_read_only_members_cannot_change_follow_up_templates(
    make_app: Callable[..., Any], world: dict[str, Any], app_conn: AppConnection
) -> None:
    async with signed_in(make_app, app_conn, world["reader"]) as client:
        response = await client.post(
            f"/api/o/{world['slug']}/email-templates",
            json={
                "name": "X",
                "purpose": "follow_up",
                "attempt_number": 1,
                "subject": "Hej",
                "body": "Hej",
            },
        )
    assert response.status_code == 403
