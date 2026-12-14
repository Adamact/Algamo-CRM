"""Fictional fixtures for the isolation suite (R2): Testbolaget A and Testbolaget B.

Both organizations get records with **identical names** ("Ängsbacka AB", "Åsa Öberg"), so
a leak in a list or a search is visible. Users:

    a.member  member in A        b.member  member in B
    ab.admin  admin in both      a.reader  read_only in A

Later epics add their records declaratively:

    async def companies(env: BuilderEnv) -> dict[str, Any]:
        ...  # create one record per side with env.owner, env.defer(cleanup) if needed
        return {"a": a_company, "b": b_company}

    register_builder("company", companies)

and refer to them from an endpoint's isolation fixture: `isolation=lambda f: {"path":
{"company_id": f.b.company.id}}`. The fixture returns `path` (path parameters), an
optional `json` body and an optional `"expect": "no_effect"` for bulk endpoints that
answer 2xx as a no-op instead of 404 (B must still be unchanged).
"""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

from psycopg import sql

from integration.conftest import AppConnection
from integration.tenancy import (
    add_member,
    create_from_template,
    create_user,
    drop_table,
    in_context,
)

IDENTICAL_NAMES = ("Ängsbacka AB", "Åsa Öberg")


@dataclass
class OrgSide:
    """One organization of the pair; builders' records are attributes (`f.b.company`)."""

    name: str
    org_id: uuid.UUID
    slug: str
    records: dict[str, Any] = field(default_factory=dict)

    def __getattr__(self, name: str) -> Any:
        records = self.__dict__.get("records", {})
        if name in records:
            return records[name]
        raise AttributeError(f"no isolation record {name!r} (register a builder for it)")

    def identifiers(self) -> set[str]:
        """Strings that must never appear in the other organization's responses."""
        values = {str(self.org_id), self.slug}
        for record in self.records.values():
            for attr in ("id", "org_id"):
                value = getattr(record, attr, None)
                if value is not None:
                    values.add(str(value))
        return values


@dataclass
class IsolationFixtures:
    a: OrgSide
    b: OrgSide
    users: dict[str, uuid.UUID]

    def swapped(self) -> "IsolationFixtures":
        """A and B exchanged: a fixture then names A's records (role checks within A)."""
        return IsolationFixtures(a=self.b, b=self.a, users=self.users)


@dataclass
class BuilderEnv:
    owner: AppConnection
    a: OrgSide
    b: OrgSide
    cleanups: list[Callable[[], Awaitable[None]]] = field(default_factory=list)

    def defer(self, cleanup: Callable[[], Awaitable[None]]) -> None:
        self.cleanups.append(cleanup)


Builder = Callable[[BuilderEnv], Awaitable[dict[str, Any]]]
BUILDERS: dict[str, Builder] = {}


def register_builder(name: str, builder: Builder) -> None:
    if name in BUILDERS:
        raise ValueError(f"isolation builder {name!r} is already registered")
    BUILDERS[name] = builder


async def _create_org(owner: AppConnection, name: str, slug: str) -> uuid.UUID:
    org_id = uuid.uuid4()
    async with in_context(owner, org_id=org_id):
        await owner.execute(
            "insert into organizations (id, name, slug) values (%s, %s, %s)", (org_id, name, slug)
        )
    return org_id


async def _user(owner: AppConnection, local: str, suffix: str) -> uuid.UUID:
    user_id = await create_user(owner)
    await owner.execute(
        "update users set email = %s, display_name = %s where id = %s",
        (f"{local}.{suffix}@example.com", local.replace(".", " ").title(), user_id),
    )
    return user_id


async def build(owner: AppConnection) -> tuple[IsolationFixtures, BuilderEnv]:
    suffix = uuid.uuid4().hex[:6]
    a = OrgSide("Testbolaget A", uuid.uuid4(), f"testbolaget-a-{suffix}")
    b = OrgSide("Testbolaget B", uuid.uuid4(), f"testbolaget-b-{suffix}")
    for side in (a, b):
        side.org_id = await _create_org(owner, side.name, side.slug)
        # Flags that hide whole route groups (Fortnox, #129) are on, so the contract
        # reaches the endpoints behind them instead of their 404.
        async with in_context(owner, org_id=side.org_id):
            await owner.execute(
                "update organizations set settings = jsonb_set(settings, '{integrations}',"
                " '{\"fortnox_enabled\": true}', true) where id = %s",
                (side.org_id,),
            )
    users = {
        "a_member": await _user(owner, "a.member", suffix),
        "b_member": await _user(owner, "b.member", suffix),
        "ab_admin": await _user(owner, "ab.admin", suffix),
        "a_reader": await _user(owner, "a.reader", suffix),
    }
    await add_member(owner, a.org_id, users["a_member"], role="member")
    await add_member(owner, b.org_id, users["b_member"], role="member")
    await add_member(owner, a.org_id, users["ab_admin"], role="admin")
    await add_member(owner, b.org_id, users["ab_admin"], role="admin")
    await add_member(owner, a.org_id, users["a_reader"], role="read_only")

    env = BuilderEnv(owner=owner, a=a, b=b)
    for name, builder in BUILDERS.items():
        built = await builder(env)
        a.records[name], b.records[name] = built["a"], built["b"]
    return IsolationFixtures(a=a, b=b, users=users), env


# --- built-in builder: an org-scoped table with identical names in both organizations ---


async def _items(env: BuilderEnv) -> dict[str, Any]:
    """A table from the org-scoped template (RLS, history, soft delete) with the same two
    names in A and B. Raw SQL and search checks use it."""
    table = f"iso_items_{uuid.uuid4().hex[:8]}"
    await create_from_template(env.owner, table)

    async def drop() -> None:
        await drop_table(env.owner, table)

    env.defer(drop)
    result: dict[str, Any] = {}
    for key, side in (("a", env.a), ("b", env.b)):
        ids = []
        async with in_context(env.owner, org_id=side.org_id):
            for name in IDENTICAL_NAMES:
                cur = await env.owner.execute(
                    sql.SQL(
                        "insert into {} (organization_id, name) values (%s, %s) returning id"
                    ).format(sql.Identifier(table)),
                    (side.org_id, name),
                )
                row = await cur.fetchone()
                assert row is not None
                ids.append(row["id"])
        result[key] = SimpleNamespace(table=table, id=ids[0], ids=ids, names=IDENTICAL_NAMES)
    return result


register_builder("items", _items)


# --- built-in builder: a soft-deletable record for the Papperskorg endpoints (#21) -------


async def _trash_record(env: BuilderEnv) -> dict[str, Any]:
    """A soft-deletable entity type (a template table registered for this test) with one
    live record per organization. Until an entity epic registers a real soft-deletable
    type, the delete/restore endpoints' fixtures (`other_org_record`) use this one."""
    from crm.entities.registry import REGISTRY, EntityType, FieldSpec

    table = f"iso_trash_{uuid.uuid4().hex[:8]}"
    await create_from_template(env.owner, table)
    await env.owner.execute("select crm_track_history(%s::regclass, %s)", (table, table))
    REGISTRY.register(
        EntityType(
            entity_type=table,
            table=table,
            label_key=f"entities.{table}",
            display_sql="name",
            href_template="/o/{org_slug}/test/{id}",
            fields={"name": FieldSpec("fields.test.name", "text")},
            soft_deletable=True,
            generic_trash=True,
        )
    )

    async def cleanup() -> None:
        REGISTRY.unregister(table)
        await drop_table(env.owner, table)

    env.defer(cleanup)
    result: dict[str, Any] = {}
    for key, side in (("a", env.a), ("b", env.b)):
        async with in_context(env.owner, org_id=side.org_id):
            cur = await env.owner.execute(
                sql.SQL(
                    "insert into {} (organization_id, name) values (%s, %s) returning id"
                ).format(sql.Identifier(table)),
                (side.org_id, IDENTICAL_NAMES[0]),
            )
            row = await cur.fetchone()
        assert row is not None
        result[key] = SimpleNamespace(entity_type=table, id=row["id"])
    return result


register_builder("trash_record", _trash_record)


# --- memberships (#26): each side's ordinary member --------------------------------------


async def _membership(env: BuilderEnv) -> dict[str, Any]:
    """The membership of `a.member` in A and of `b.member` in B."""
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        async with in_context(env.owner, org_id=side.org_id):
            cur = await env.owner.execute(
                "select id from memberships where organization_id = %s and role = 'member'",
                (side.org_id,),
            )
            row = await cur.fetchone()
        assert row is not None
        records[key] = SimpleNamespace(id=row["id"], org_id=side.org_id)
    return records


register_builder("membership", _membership)


# --- invitations (#24): one pending invitation per side ----------------------------------


async def _invitation(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        async with in_context(env.owner, org_id=side.org_id):
            cur = await env.owner.execute(
                "insert into invitations (organization_id, email, role, token_hash)"
                " values (%s, %s, 'member', %s) returning id",
                (side.org_id, f"inbjuden.{key}@example.com", uuid.uuid4().bytes * 2),
            )
            row = await cur.fetchone()
        assert row is not None
        records[key] = SimpleNamespace(id=row["id"], org_id=side.org_id)
    return records


register_builder("invitation", _invitation)


# --- an ownable record (#30): a fixture table with an owner column in both orgs ----------


async def _owned_record(env: BuilderEnv) -> dict[str, Any]:
    from crm.entities.registry import REGISTRY, EntityType, FieldSpec, Ownable

    table = f"iso_owned_{uuid.uuid4().hex[:8]}"
    await create_from_template(env.owner, table)
    await env.owner.execute("select crm_add_owner_column(%s::regclass)", (table,))
    REGISTRY.register(
        EntityType(
            entity_type=table,
            table=table,
            label_key=f"entities.{table}",
            display_sql="name",
            href_template="/o/{org_slug}/test/{id}",
            fields={"name": FieldSpec("fields.test.name", "text")},
            ownable=Ownable(),
            soft_deletable=True,
            generic_trash=True,
        )
    )
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        async with in_context(env.owner, org_id=side.org_id):
            cur = await env.owner.execute(
                sql.SQL(
                    "insert into {} (organization_id, name) values (%s, %s) returning id"
                ).format(sql.Identifier(table)),
                (side.org_id, IDENTICAL_NAMES[0]),
            )
            row = await cur.fetchone()
        assert row is not None
        records[key] = SimpleNamespace(id=row["id"], org_id=side.org_id, entity_type=table)

    async def cleanup() -> None:
        REGISTRY.unregister(table)
        await drop_table(env.owner, table)

    env.defer(cleanup)
    return records


register_builder("owned_record", _owned_record)


# --- companies (#34): one company and one tag per side -----------------------------------


async def _company(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        async with in_context(env.owner, org_id=side.org_id):
            cur = await env.owner.execute(
                "insert into companies (organization_id, name, status) values (%s, %s, 'lead')"
                " returning id",
                (side.org_id, IDENTICAL_NAMES[0]),
            )
            company = await cur.fetchone()
            cur = await env.owner.execute(
                "insert into tags (organization_id, name) values (%s, %s) returning id",
                (side.org_id, f"Isolering {uuid.uuid4().hex[:6]}"),
            )
            tag = await cur.fetchone()
        assert company is not None and tag is not None
        records[key] = SimpleNamespace(id=company["id"], org_id=side.org_id, tag_id=tag["id"])
    return records


register_builder("company", _company)


# --- people (#36): one person with an address and a tag per side -------------------------


async def _person(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        async with in_context(env.owner, org_id=side.org_id):
            cur = await env.owner.execute(
                "insert into people (organization_id, first_name, last_name, outreach_status)"
                " values (%s, 'Åsa', 'Öberg', 'not_contacted') returning id",
                (side.org_id,),
            )
            person = await cur.fetchone()
            assert person is not None
            cur = await env.owner.execute(
                "insert into person_emails (organization_id, person_id, email, is_primary)"
                " values (%s, %s, %s, true) returning id",
                (side.org_id, person["id"], f"asa.{uuid.uuid4().hex[:6]}@example.com"),
            )
            email = await cur.fetchone()
            cur = await env.owner.execute(
                "insert into tags (organization_id, name) values (%s, %s) returning id",
                (side.org_id, f"Person {uuid.uuid4().hex[:6]}"),
            )
            tag = await cur.fetchone()
        assert email is not None and tag is not None
        records[key] = SimpleNamespace(
            id=person["id"], org_id=side.org_id, email_id=email["id"], tag_id=tag["id"]
        )
    return records


register_builder("person", _person)


# --- deals (#37): a pipeline, a stage and a deal per side --------------------------------


async def _deal(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        async with in_context(env.owner, org_id=side.org_id):
            cur = await env.owner.execute(
                "insert into pipelines (organization_id, name, kind, currency, position)"
                " values (%s, 'Isolering', 'sales', 'SEK', 99) returning id",
                (side.org_id,),
            )
            pipeline = await cur.fetchone()
            assert pipeline is not None
            cur = await env.owner.execute(
                "insert into pipeline_stages (organization_id, pipeline_id, key, name, category,"
                " position) values (%s, %s, 'iso', 'Iso', 'open', 0) returning id",
                (side.org_id, pipeline["id"]),
            )
            stage = await cur.fetchone()
            assert stage is not None
            cur = await env.owner.execute(
                "insert into deals (organization_id, name, pipeline_id, stage_id, currency,"
                " position) values (%s, %s, %s, %s, 'SEK', 'a0') returning id",
                (side.org_id, IDENTICAL_NAMES[0], pipeline["id"], stage["id"]),
            )
            deal = await cur.fetchone()
        assert deal is not None
        records[key] = SimpleNamespace(id=deal["id"], org_id=side.org_id, stage_id=stage["id"])
    return records


register_builder("deal", _deal)


# --- mailbox links (#67, #70): one member's mailbox linked in each organization ---------


async def _mail_link(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        user = await create_user(env.owner)
        await add_member(env.owner, side.org_id, user, role="member")
        async with in_context(env.owner, user_id=user):
            cur = await env.owner.execute(
                "insert into mail_accounts (user_id, provider, email_address,"
                " provider_account_id) values (%s, 'microsoft', %s, %s) returning id",
                (user, f"postlada.{key}.{uuid.uuid4().hex[:6]}@example.com", uuid.uuid4().hex),
            )
            account = await cur.fetchone()
        assert account is not None
        async with in_context(env.owner, org_id=side.org_id, user_id=user):
            cur = await env.owner.execute(
                "insert into mail_account_org_links (organization_id, mail_account_id, user_id)"
                " values (%s, %s, %s) returning id",
                (side.org_id, account["id"], user),
            )
            link = await cur.fetchone()
        assert link is not None
        records[key] = SimpleNamespace(id=link["id"], org_id=side.org_id)
    return records


register_builder("mail_link", _mail_link)


# --- stored email (#77, #80): one synced message per side, the same subject ---------------


async def _email_message(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        user = await create_user(env.owner)
        await add_member(env.owner, side.org_id, user, role="member")
        async with in_context(env.owner, user_id=user):
            # Never due for the sync tick (see tests/integration/test_mail_sync.py).
            cur = await env.owner.execute(
                "insert into mail_accounts (user_id, provider, email_address,"
                " provider_account_id, sync_locked_until)"
                " values (%s, 'microsoft', %s, %s, now() + interval '100 years') returning id",
                (user, f"inkorg.{key}.{uuid.uuid4().hex[:6]}@example.com", uuid.uuid4().hex),
            )
            account = await cur.fetchone()
        assert account is not None
        async with in_context(env.owner, org_id=side.org_id, user_id=user):
            await env.owner.execute(
                "insert into mail_account_org_links (organization_id, mail_account_id, user_id,"
                " share_level) values (%s, %s, %s, 'full')",
                (side.org_id, account["id"], user),
            )
            cur = await env.owner.execute(
                "insert into email_messages (organization_id, dedupe_key, direction, subject,"
                " body_preview, body_text, from_address, received_at)"
                " values (%s, %s, 'inbound', %s, 'Hej', 'Hej igen', 'asa.oberg@example.com',"
                " now()) returning id",
                (side.org_id, f"<{uuid.uuid4().hex}@example.com>", IDENTICAL_NAMES[0]),
            )
            message = await cur.fetchone()
            assert message is not None
            await env.owner.execute(
                "insert into email_message_sources (organization_id, email_message_id,"
                " mail_account_id, user_id, provider_message_id, folder_id, web_link)"
                " values (%s, %s, %s, %s, %s, 'inbox', 'https://outlook.example/1')",
                (side.org_id, message["id"], account["id"], user, uuid.uuid4().hex),
            )
        records[key] = SimpleNamespace(id=message["id"], org_id=side.org_id)
    return records


register_builder("email_message", _email_message)


# --- email templates (#72): one template per side with the same name ------------------


async def _email_template(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        async with in_context(env.owner, org_id=side.org_id):
            cur = await env.owner.execute(
                "insert into email_templates (organization_id, name, purpose, subject, body)"
                " values (%s, %s, 'outreach', 'Hej', 'Hej {kontakt.fornamn}') returning id",
                (side.org_id, IDENTICAL_NAMES[0]),
            )
            row = await cur.fetchone()
        assert row is not None
        records[key] = SimpleNamespace(id=row["id"], org_id=side.org_id)
    return records


register_builder("email_template", _email_template)


# --- saved column mappings (#66): one template per side with the same name -------------------


async def _import_mapping(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        async with in_context(env.owner, org_id=side.org_id):
            cur = await env.owner.execute(
                "insert into import_mapping_templates (organization_id, name, shape,"
                " header_fingerprint, headers, mapping) values (%s, %s, 'companies', %s,"
                " array['Namn'], %s) returning id",
                (
                    side.org_id,
                    IDENTICAL_NAMES[0],
                    "a" * 64,
                    '{"version": 1, "columns": [{"header": "Namn", "target": {"kind": "ignore"}}]}',
                ),
            )
            row = await cur.fetchone()
        assert row is not None
        records[key] = SimpleNamespace(id=row["id"], org_id=side.org_id)
    return records


register_builder("import_mapping", _import_mapping)


# --- prepared emails (#74): one draft per side, for a contact with the same name ----------


async def _email_draft(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        user = await create_user(env.owner)
        await add_member(env.owner, side.org_id, user, role="member")
        address = f"utkast.{key}.{uuid.uuid4().hex[:6]}@example.com"
        async with in_context(env.owner, org_id=side.org_id):
            cur = await env.owner.execute(
                "insert into people (organization_id, first_name, last_name, outreach_status)"
                " values (%s, 'Åsa', 'Öberg', 'not_contacted') returning id",
                (side.org_id,),
            )
            person = await cur.fetchone()
            assert person is not None
            await env.owner.execute(
                "insert into person_emails (organization_id, person_id, email, is_primary)"
                " values (%s, %s, %s, true)",
                (side.org_id, person["id"], address),
            )
            cur = await env.owner.execute(
                "insert into email_drafts (id, organization_id, user_id, contact_id,"
                " to_addresses, subject, body_text, open_method, status)"
                " values (gen_random_uuid(), %s, %s, %s, %s, %s, 'Hej Åsa', 'eml', 'created')"
                " returning id",
                (side.org_id, user, person["id"], [address], IDENTICAL_NAMES[0]),
            )
            row = await cur.fetchone()
        assert row is not None
        records[key] = SimpleNamespace(
            id=row["id"], org_id=side.org_id, contact_id=person["id"], user_id=user
        )
    return records


register_builder("email_draft", _email_draft)


# --- outreach events (#81): one manually marked send per side ----------------------------


async def _outreach_event(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        async with in_context(env.owner, org_id=side.org_id):
            cur = await env.owner.execute(
                "insert into people (organization_id, first_name, last_name, outreach_status)"
                " values (%s, 'Åsa', 'Öberg', 'contacted') returning id",
                (side.org_id,),
            )
            person = await cur.fetchone()
            assert person is not None
            cur = await env.owner.execute(
                "insert into outreach_events (organization_id, contact_id, type, channel,"
                " recipient_role, occurred_at, source, subject)"
                " values (%s, %s, 'sent', 'email', 'to', now(), 'manual', %s) returning id",
                (side.org_id, person["id"], IDENTICAL_NAMES[0]),
            )
            row = await cur.fetchone()
        assert row is not None
        records[key] = SimpleNamespace(id=row["id"], org_id=side.org_id, contact_id=person["id"])
    return records


register_builder("outreach_event", _outreach_event)


# --- follow-ups (#91): one open manual reminder per side ------------------------------------


async def _follow_up(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        user = await create_user(env.owner)
        await add_member(env.owner, side.org_id, user, role="member")
        async with in_context(env.owner, org_id=side.org_id):
            cur = await env.owner.execute(
                "insert into people (organization_id, first_name, last_name, outreach_status)"
                " values (%s, 'Åsa', 'Öberg', 'contacted') returning id",
                (side.org_id,),
            )
            person = await cur.fetchone()
            assert person is not None
            cur = await env.owner.execute(
                "insert into follow_ups (organization_id, contact_id, owner_user_id, kind,"
                " due_date, original_due_date, note)"
                " values (%s, %s, %s, 'manual', current_date + 3, current_date + 3, %s)"
                " returning id",
                (side.org_id, person["id"], user, IDENTICAL_NAMES[0]),
            )
            row = await cur.fetchone()
        assert row is not None
        records[key] = SimpleNamespace(
            id=row["id"], org_id=side.org_id, contact_id=person["id"], owner_user_id=user
        )
    return records


register_builder("follow_up", _follow_up)


# --- notifications (#96): one unread notification per side, for a member of that side --------


async def _notification(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        user = await create_user(env.owner)
        await add_member(env.owner, side.org_id, user, role="member")
        async with in_context(env.owner, org_id=side.org_id):
            cur = await env.owner.execute(
                "insert into notifications (organization_id, recipient_user_id, type, params,"
                " link_path, dedupe_key) values (%s, %s, 'daily_summary',"
                " '{\"due\": 1, \"overdue\": 0, \"tasks\": 0}', '/follow-ups', 'summary:isolation')"
                " returning id",
                (side.org_id, user),
            )
            row = await cur.fetchone()
        assert row is not None
        records[key] = SimpleNamespace(id=row["id"], org_id=side.org_id, recipient_user_id=user)
    return records


register_builder("notification", _notification)


# --- notes (#40): a company with a linked note per side ----------------------------------


async def _note(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        async with in_context(env.owner, org_id=side.org_id):
            cur = await env.owner.execute(
                "insert into companies (organization_id, name, status) values (%s, %s, 'lead')"
                " returning id",
                (side.org_id, IDENTICAL_NAMES[0]),
            )
            company = await cur.fetchone()
            cur = await env.owner.execute(
                "insert into notes (organization_id, title, body, body_text)"
                " values (%s, 'Möte', '{\"type\": \"doc\"}', 'Möte') returning id",
                (side.org_id,),
            )
            note = await cur.fetchone()
            assert company is not None and note is not None
            cur = await env.owner.execute(
                "insert into note_links (organization_id, note_id, company_id)"
                " values (%s, %s, %s) returning id",
                (side.org_id, note["id"], company["id"]),
            )
            link = await cur.fetchone()
        assert link is not None
        records[key] = SimpleNamespace(
            id=note["id"], org_id=side.org_id, company_id=company["id"], link_id=link["id"]
        )
    return records


register_builder("note", _note)


# --- saved views and favorites (#43) ------------------------------------------------


async def _saved_view(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        async with in_context(env.owner, org_id=side.org_id):
            cur = await env.owner.execute(
                "insert into saved_views (organization_id, object_type, name, visibility,"
                " config) values (%s, 'company', %s, 'organization', '{\"version\": 1}')"
                " returning id",
                (side.org_id, IDENTICAL_NAMES[0]),
            )
            row = await cur.fetchone()
        assert row is not None
        records[key] = SimpleNamespace(id=row["id"], org_id=side.org_id)
    return records


async def _favorite(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        user = await create_user(env.owner)
        await add_member(env.owner, side.org_id, user, role="member")
        async with in_context(env.owner, org_id=side.org_id):
            cur = await env.owner.execute(
                "insert into companies (organization_id, name, status) values (%s, %s, 'lead')"
                " returning id",
                (side.org_id, IDENTICAL_NAMES[0]),
            )
            company = await cur.fetchone()
            assert company is not None
            cur = await env.owner.execute(
                "insert into favorites (organization_id, user_id, target_type, target_id,"
                " position) values (%s, %s, 'company', %s, 'a0') returning id",
                (side.org_id, user, company["id"]),
            )
            row = await cur.fetchone()
        assert row is not None
        records[key] = SimpleNamespace(id=row["id"], org_id=side.org_id, target_id=company["id"])
    return records


register_builder("saved_view", _saved_view)
register_builder("favorite", _favorite)


# --- email exclusions (#78): one org-wide exclusion per side -----------------------------


async def _email_exclusion(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        async with in_context(env.owner, org_id=side.org_id):
            cur = await env.owner.execute(
                "insert into email_exclusions (organization_id, pattern)"
                " values (%s, '@exempel-revisor.test') returning id",
                (side.org_id,),
            )
            row = await cur.fetchone()
        assert row is not None
        records[key] = SimpleNamespace(id=row["id"], org_id=side.org_id)
    return records


register_builder("email_exclusion", _email_exclusion)


# --- tasks (#41): a company with a linked task per side ----------------------------------


async def _task(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        async with in_context(env.owner, org_id=side.org_id):
            cur = await env.owner.execute(
                "insert into companies (organization_id, name, status) values (%s, %s, 'lead')"
                " returning id",
                (side.org_id, IDENTICAL_NAMES[0]),
            )
            company = await cur.fetchone()
            cur = await env.owner.execute(
                "insert into tasks (organization_id, title) values (%s, 'Möte') returning id",
                (side.org_id,),
            )
            task = await cur.fetchone()
            assert company is not None and task is not None
            cur = await env.owner.execute(
                "insert into task_links (organization_id, task_id, company_id)"
                " values (%s, %s, %s) returning id",
                (side.org_id, task["id"], company["id"]),
            )
            link = await cur.fetchone()
        assert link is not None
        records[key] = SimpleNamespace(
            id=task["id"], org_id=side.org_id, company_id=company["id"], link_id=link["id"]
        )
    return records


register_builder("task", _task)


# --- pipeline settings (#46): a pipeline with open, won and lost stages, an option and a
# tag per side -----------------------------------------------------------------------------


async def _pipeline(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        async with in_context(env.owner, org_id=side.org_id):
            cur = await env.owner.execute(
                "insert into pipelines (organization_id, name, kind, currency, position)"
                " values (%s, 'Inställningar', 'sales', 'SEK', 98) returning id",
                (side.org_id,),
            )
            pipeline = await cur.fetchone()
            assert pipeline is not None
            stage_ids = []
            for position, category in enumerate(("open", "won", "lost")):
                cur = await env.owner.execute(
                    "insert into pipeline_stages (organization_id, pipeline_id, key, name,"
                    " category, position) values (%s, %s, %s, %s, %s, %s) returning id",
                    (side.org_id, pipeline["id"], category, category.title(), category, position),
                )
                stage = await cur.fetchone()
                assert stage is not None
                stage_ids.append(stage["id"])
        records[key] = SimpleNamespace(
            id=pipeline["id"], org_id=side.org_id, open_id=stage_ids[0], stage_ids=stage_ids
        )
    return records


register_builder("pipeline", _pipeline)


# --- inbound form endpoints (#123): one endpoint with one submission per side -------------


async def _inbound_endpoint(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        target = side.records["pipeline"]
        async with in_context(env.owner, org_id=side.org_id):
            # Never decrypted here: the isolation calls stop at 404 first.
            cur = await env.owner.execute(
                "insert into inbound_endpoints (organization_id, name, secret_enc,"
                " target_pipeline_id, target_stage_id) values (%s, %s, 'x', %s, %s)"
                " returning id",
                (side.org_id, IDENTICAL_NAMES[0], target.id, target.open_id),
            )
            endpoint = await cur.fetchone()
            assert endpoint is not None
            cur = await env.owner.execute(
                "insert into inbound_submissions (organization_id, endpoint_id,"
                " external_submission_id, status, error) values (%s, %s, 'iso-1', 'failed', 'x')"
                " returning id",
                (side.org_id, endpoint["id"]),
            )
            submission = await cur.fetchone()
            assert submission is not None
        records[key] = SimpleNamespace(
            id=endpoint["id"], org_id=side.org_id, submission_id=submission["id"]
        )
    return records


register_builder("inbound_endpoint", _inbound_endpoint)


async def _newsletter_signup_endpoint(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        async with in_context(env.owner, org_id=side.org_id):
            # Never decrypted here: the isolation calls stop at 404 first.
            cur = await env.owner.execute(
                "insert into newsletter_signup_endpoints (organization_id, name, secret_enc,"
                " consent_text, doi_template_ref, redirect_url)"
                " values (%s, %s, 'x', 'Ja tack.', '7', 'https://example.com/tack')"
                " returning id",
                (side.org_id, IDENTICAL_NAMES[0]),
            )
            endpoint = await cur.fetchone()
            assert endpoint is not None
        records[key] = SimpleNamespace(id=endpoint["id"], org_id=side.org_id)
    return records


register_builder("newsletter_signup_endpoint", _newsletter_signup_endpoint)


# --- outgoing webhooks (#137): one endpoint with one delivery per side --------------------


async def _webhook_endpoint(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        admin = await create_user(env.owner)
        await add_member(env.owner, side.org_id, admin, role="admin")
        async with in_context(env.owner, org_id=side.org_id):
            # Never decrypted here: the isolation calls stop at 404 first. Inactive, so the
            # dispatcher never posts it during the job checks.
            cur = await env.owner.execute(
                "insert into webhook_endpoints (organization_id, name, url, secret_enc,"
                " event_types, is_active, disabled_reason, gdpr_confirmed_by_user_id,"
                " gdpr_confirmed_at) values (%s, %s, 'https://hooks.example.com/crm', 'x',"
                " array['deal.created'], false, 'manual', %s, now()) returning id",
                (side.org_id, IDENTICAL_NAMES[0], admin),
            )
            endpoint = await cur.fetchone()
            assert endpoint is not None
            cur = await env.owner.execute(
                "insert into webhook_deliveries (organization_id, endpoint_id, event_id,"
                " event_type, payload, status, attempt) values (%s, %s, gen_random_uuid(),"
                " 'ping', '{}'::jsonb, 'dead', 8) returning id",
                (side.org_id, endpoint["id"]),
            )
            delivery = await cur.fetchone()
            assert delivery is not None
        records[key] = SimpleNamespace(
            id=endpoint["id"], org_id=side.org_id, delivery_id=delivery["id"]
        )
    return records


register_builder("webhook_endpoint", _webhook_endpoint)


async def _field_option(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        async with in_context(env.owner, org_id=side.org_id):
            cur = await env.owner.execute(
                "insert into field_options (organization_id, object_type, field_key, value,"
                " label, position) values (%s, 'company', 'status', 'iso', %s, 0) returning id",
                (side.org_id, IDENTICAL_NAMES[0]),
            )
            row = await cur.fetchone()
        assert row is not None
        records[key] = SimpleNamespace(
            id=row["id"], org_id=side.org_id, object_type="company", field_key="status"
        )
    return records


register_builder("field_option", _field_option)


async def _tag(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        async with in_context(env.owner, org_id=side.org_id):
            cur = await env.owner.execute(
                "insert into tags (organization_id, name) values (%s, %s) returning id",
                (side.org_id, IDENTICAL_NAMES[0]),
            )
            row = await cur.fetchone()
        assert row is not None
        records[key] = SimpleNamespace(id=row["id"], org_id=side.org_id)
    return records


register_builder("tag", _tag)


# --- non-working ranges (#86): one "Industrisemester" per side ---------------------------


async def _non_working_range(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        async with in_context(env.owner, org_id=side.org_id):
            cur = await env.owner.execute(
                "insert into org_non_working_days (organization_id, start_date, end_date, label)"
                " values (%s, '2026-07-06', '2026-07-31', %s) returning id",
                (side.org_id, IDENTICAL_NAMES[0]),
            )
            row = await cur.fetchone()
        assert row is not None
        records[key] = SimpleNamespace(id=row["id"], org_id=side.org_id)
    return records


register_builder("non_working_range", _non_working_range)


# --- import staging (#54): a draft batch with one source and one staged row per side ------


async def _import_batch(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        creator = await create_user(env.owner)
        await add_member(env.owner, side.org_id, creator, role="member")
        async with in_context(env.owner, org_id=side.org_id):
            cur = await env.owner.execute(
                "insert into import_batches (organization_id, created_by_user_id, name)"
                " values (%s, %s, %s) returning id",
                (side.org_id, creator, IDENTICAL_NAMES[0]),
            )
            batch = await cur.fetchone()
            assert batch is not None
            cur = await env.owner.execute(
                "insert into import_sources (organization_id, batch_id, position, file_name,"
                " file_size_bytes, file_sha256, shape) values (%s, %s, 0, 'kunder.csv', 10,"
                " %s, 'companies') returning id",
                (side.org_id, batch["id"], "b" * 64),
            )
            source = await cur.fetchone()
            assert source is not None
            cur = await env.owner.execute(
                "insert into import_rows (organization_id, batch_id, source_id,"
                " source_row_number, entity_type, group_key, values, status)"
                " values (%s, %s, %s, 2, 'company', 'g', %s, 'valid') returning id",
                (side.org_id, batch["id"], source["id"], f'{{"name": "{IDENTICAL_NAMES[0]}"}}'),
            )
            row = await cur.fetchone()
            assert row is not None
        records[key] = SimpleNamespace(
            id=batch["id"], org_id=side.org_id, source_id=source["id"], row_id=row["id"]
        )
    return records


register_builder("import_batch", _import_batch)


# --- sponsorship (#49): a sponsorship pipeline, a deal, a package and a contribution ------


async def _sponsorship(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        async with in_context(env.owner, org_id=side.org_id):
            cur = await env.owner.execute(
                "insert into pipelines (organization_id, name, kind, currency, position)"
                " values (%s, 'Sponsring iso', 'sponsorship', 'SEK', 98) returning id",
                (side.org_id,),
            )
            pipeline = await cur.fetchone()
            assert pipeline is not None
            cur = await env.owner.execute(
                "insert into pipeline_stages (organization_id, pipeline_id, key, name, category,"
                " position) values (%s, %s, 'iso_s', 'Iso', 'open', 0) returning id",
                (side.org_id, pipeline["id"]),
            )
            stage = await cur.fetchone()
            assert stage is not None
            cur = await env.owner.execute(
                "insert into sponsorship_packages (organization_id, name, position)"
                " values (%s, 'Guld', 1) returning id",
                (side.org_id,),
            )
            package = await cur.fetchone()
            assert package is not None
            cur = await env.owner.execute(
                "insert into deals (organization_id, name, pipeline_id, stage_id, currency,"
                " position, sponsorship_package_id, season)"
                " values (%s, %s, %s, %s, 'SEK', 'a0', %s, '2026/27') returning id",
                (side.org_id, IDENTICAL_NAMES[0], pipeline["id"], stage["id"], package["id"]),
            )
            deal = await cur.fetchone()
            assert deal is not None
            cur = await env.owner.execute(
                "insert into deal_contributions (organization_id, deal_id, type, description,"
                " estimated_value_minor, position) values (%s, %s, 'product', 'Material',"
                " 1500000, 1) returning id",
                (side.org_id, deal["id"]),
            )
            contribution = await cur.fetchone()
        assert contribution is not None
        records[key] = SimpleNamespace(
            id=contribution["id"],
            org_id=side.org_id,
            deal_id=deal["id"],
            package_id=package["id"],
        )
    return records


register_builder("sponsorship", _sponsorship)


# --- sponsor obligations (#50): a sponsorship deal and an obligation per side ----------------


async def _obligation(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        async with in_context(env.owner, org_id=side.org_id):
            cur = await env.owner.execute(
                "insert into pipelines (organization_id, name, kind, currency, position)"
                " values (%s, 'Motprestation iso', 'sponsorship', 'SEK', 97) returning id",
                (side.org_id,),
            )
            pipeline = await cur.fetchone()
            assert pipeline is not None
            cur = await env.owner.execute(
                "insert into pipeline_stages (organization_id, pipeline_id, key, name, category,"
                " position) values (%s, %s, 'iso_o', 'Iso', 'open', 0) returning id",
                (side.org_id, pipeline["id"]),
            )
            stage = await cur.fetchone()
            assert stage is not None
            cur = await env.owner.execute(
                "insert into deals (organization_id, name, pipeline_id, stage_id, currency,"
                " position) values (%s, %s, %s, %s, 'SEK', 'a0') returning id",
                (side.org_id, IDENTICAL_NAMES[0], pipeline["id"], stage["id"]),
            )
            deal = await cur.fetchone()
            assert deal is not None
            cur = await env.owner.execute(
                "insert into sponsor_obligations (organization_id, deal_id, type, description)"
                " values (%s, %s, 'logo_placement', %s) returning id",
                (side.org_id, deal["id"], IDENTICAL_NAMES[0]),
            )
            obligation = await cur.fetchone()
        assert obligation is not None
        records[key] = SimpleNamespace(id=obligation["id"], org_id=side.org_id, deal_id=deal["id"])
    return records


register_builder("obligation", _obligation)


# --- custom fields (#47): one definition per side ---------------------------------------------


async def _custom_field(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        async with in_context(env.owner, org_id=side.org_id):
            cur = await env.owner.execute(
                "insert into custom_field_definitions (organization_id, object_type, key, label,"
                " type, position) values (%s, 'company', 'alumn', 'Alumn', 'boolean', 1)"
                " returning id",
                (side.org_id,),
            )
            row = await cur.fetchone()
        assert row is not None
        records[key] = SimpleNamespace(id=row["id"], org_id=side.org_id)
    return records


register_builder("custom_field", _custom_field)


# --- merges (#62): two companies and one recorded merge per side --------------------------


async def _merge(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        async with in_context(env.owner, org_id=side.org_id):
            ids = []
            for name in ("Exempel Grossisten AB", "Exempel Grossisten i Malmö AB"):
                cur = await env.owner.execute(
                    "insert into companies (organization_id, name, status) values (%s, %s, 'lead')"
                    " returning id",
                    (side.org_id, name),
                )
                row = await cur.fetchone()
                assert row is not None
                ids.append(row["id"])
            cur = await env.owner.execute(
                "insert into merge_operations (organization_id, entity_type, survivor_id,"
                " merged_id, survivor_snapshot, merged_snapshot)"
                " values (%s, 'company', %s, %s, '{}', '{}') returning id",
                (side.org_id, ids[0], ids[1]),
            )
            op = await cur.fetchone()
        assert op is not None
        records[key] = SimpleNamespace(
            id=op["id"], operation_id=op["id"], a=ids[0], b=ids[1], org_id=side.org_id
        )
    return records


register_builder("merge", _merge)


# --- API keys (#135): one key per side, with the same name ----------------------------


async def _api_key(env: BuilderEnv) -> dict[str, Any]:
    from crm.public_api.keys import generate_key

    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        new = generate_key()
        async with in_context(env.owner, org_id=side.org_id):
            cur = await env.owner.execute(
                "insert into api_keys (organization_id, name, key_prefix, key_hash, scopes)"
                " values (%s, 'Hemsidan', %s, %s, '{read}') returning id",
                (side.org_id, new.prefix, new.hash),
            )
            row = await cur.fetchone()
        assert row is not None
        records[key] = SimpleNamespace(id=row["id"], org_id=side.org_id, key=new.key)
    return records


register_builder("api_key", _api_key)


# --- Claude connector (#391): one connection (grant) per side, of one registered client --


async def _mcp_grant(env: BuilderEnv) -> dict[str, Any]:
    client_id = str(uuid.uuid4())
    await env.owner.execute(
        "insert into mcp_oauth_clients (client_id, metadata, client_name)"
        " values (%s, '{}', 'Claude')",
        (client_id,),
    )
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        user = await create_user(env.owner)
        async with in_context(env.owner, org_id=side.org_id):
            cur = await env.owner.execute(
                "insert into mcp_grants (organization_id, user_id, client_id, client_name,"
                " scopes) values (%s, %s, %s, 'Claude', '{crm.read}') returning id",
                (side.org_id, user, client_id),
            )
            row = await cur.fetchone()
        assert row is not None
        records[key] = SimpleNamespace(id=row["id"], org_id=side.org_id)
    return records


register_builder("mcp_grant", _mcp_grant)


# --- quotes (#119): a deal with a company, a tier and a quote per side -------------------------


async def _quote(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        async with in_context(env.owner, org_id=side.org_id):
            cur = await env.owner.execute(
                "insert into pipelines (organization_id, name, kind, currency, position)"
                " values (%s, 'Offert iso', 'sales', 'SEK', 96) returning id",
                (side.org_id,),
            )
            pipeline = await cur.fetchone()
            assert pipeline is not None
            cur = await env.owner.execute(
                "insert into pipeline_stages (organization_id, pipeline_id, key, name, category,"
                " position) values (%s, %s, 'iso_q', 'Iso', 'open', 0) returning id",
                (side.org_id, pipeline["id"]),
            )
            stage = await cur.fetchone()
            assert stage is not None
            cur = await env.owner.execute(
                "insert into companies (organization_id, name, status) values (%s, %s, 'lead')"
                " returning id",
                (side.org_id, IDENTICAL_NAMES[0]),
            )
            company = await cur.fetchone()
            assert company is not None
            cur = await env.owner.execute(
                "insert into deals (organization_id, name, pipeline_id, stage_id, company_id,"
                " currency, position) values (%s, %s, %s, %s, %s, 'SEK', 'a0') returning id",
                (side.org_id, IDENTICAL_NAMES[0], pipeline["id"], stage["id"], company["id"]),
            )
            deal = await cur.fetchone()
            assert deal is not None
            cur = await env.owner.execute(
                "insert into quote_tiers (organization_id, name, position)"
                " values (%s, 'Kontroll iso', 1) returning id",
                (side.org_id,),
            )
            tier = await cur.fetchone()
            assert tier is not None
            cur = await env.owner.execute(
                "insert into quotes (organization_id, deal_id, company_id, quote_number, title,"
                " tier_id) values (%s, %s, %s, %s, %s, %s) returning id",
                (
                    side.org_id,
                    deal["id"],
                    company["id"],
                    f"OFF-2026-{uuid.uuid4().int % 10000:04d}",
                    IDENTICAL_NAMES[0],
                    tier["id"],
                ),
            )
            quote = await cur.fetchone()
        assert quote is not None
        records[key] = SimpleNamespace(
            id=quote["id"],
            org_id=side.org_id,
            deal_id=deal["id"],
            company_id=company["id"],
            tier_id=tier["id"],
        )
    return records


register_builder("quote", _quote)


# --- the quote's PDF (#122): one version per side (no file: isolation stops before it) ------


async def _attachment(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        quote = side.records["quote"]
        attachment_id = uuid.uuid4()
        async with in_context(env.owner, org_id=side.org_id):
            await env.owner.execute(
                "insert into attachments (id, organization_id, target_type, target_id,"
                " file_name, size_bytes, sha256, storage_key, key_enc, version)"
                " values (%s, %s, 'quote', %s, 'Offert Ängsbacka.pdf', 1000, %s, %s, 'x', 1)",
                (
                    attachment_id,
                    side.org_id,
                    quote.id,
                    "0" * 64,
                    f"{side.org_id}/quotes/{quote.id}/{attachment_id}.pdf.enc",
                ),
            )
        records[key] = SimpleNamespace(id=attachment_id, quote_id=quote.id)
    return records


register_builder("attachment", _attachment)


# --- an outreach batch (#144) in preview with one item per side -------------------------


async def _outreach_batch(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    creator = await create_user(env.owner)
    for key, side in (("a", env.a), ("b", env.b)):
        person = side.records["person"]
        async with in_context(env.owner, org_id=side.org_id):
            cur = await env.owner.execute(
                "insert into outreach_batches (organization_id, name, subject, body, source,"
                " created_by_user_id) values (%s, 'Utskick Ängsbacka', 'Hej', 'Hej!',"
                " 'selection', %s) returning id",
                (side.org_id, creator),
            )
            batch = await cur.fetchone()
            assert batch is not None
            cur = await env.owner.execute(
                "insert into outreach_batch_items (organization_id, batch_id, person_id,"
                " position, to_email, subject, body_text) values (%s, %s, %s, 0,"
                " 'kontakt@example.com', 'Hej', 'Hej!') returning id",
                (side.org_id, batch["id"], person.id),
            )
            item = await cur.fetchone()
            assert item is not None
        records[key] = SimpleNamespace(id=batch["id"], item_id=item["id"])
    return records


register_builder("outreach_batch", _outreach_batch)


# --- newsletter consent (#138): a customer with an existing-customer consent and a ------
# --- marketing suppression per side --------------------------------------------------------


async def _newsletter(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    attester = await create_user(env.owner)
    for key, side in (("a", env.a), ("b", env.b)):
        async with in_context(env.owner, org_id=side.org_id):
            cur = await env.owner.execute(
                "insert into companies (organization_id, name, status)"
                " values (%s, %s, 'customer') returning id",
                (side.org_id, IDENTICAL_NAMES[0]),
            )
            company = await cur.fetchone()
            assert company is not None
            cur = await env.owner.execute(
                "insert into people (organization_id, first_name, last_name, outreach_status,"
                " company_id) values (%s, 'Åsa', 'Öberg', 'not_contacted', %s) returning id",
                (side.org_id, company["id"]),
            )
            person = await cur.fetchone()
            assert person is not None
            address = f"asa.nyhetsbrev.{uuid.uuid4().hex[:6]}@example.com"
            await env.owner.execute(
                "insert into person_emails (organization_id, person_id, email, is_primary)"
                " values (%s, %s, %s, true)",
                (side.org_id, person["id"], address),
            )
            cur = await env.owner.execute(
                "insert into marketing_consents (organization_id, person_id, email_hash, email,"
                " basis, status, source, requested_at, confirmed_at, customer_since,"
                " opt_out_offered_at_collection, attested_by_user_id, ip_address)"
                " values (%s, %s, %s, %s, 'existing_customer', 'confirmed', 'crm_manual',"
                " now(), now(), '2025-01-01', true, %s, '192.0.2.1') returning id",
                (side.org_id, person["id"], uuid.uuid4().hex * 2, address, attester),
            )
            consent = await cur.fetchone()
        assert consent is not None
        records[key] = SimpleNamespace(id=consent["id"], org_id=side.org_id, person_id=person["id"])
    return records


async def _marketing_suppression(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        async with in_context(env.owner, org_id=side.org_id):
            cur = await env.owner.execute(
                "insert into marketing_suppressions (organization_id, email_hash, reason, source)"
                " values (%s, %s, 'unsubscribed', 'esp_unsubscribe') returning id",
                (side.org_id, uuid.uuid4().hex * 2),
            )
            suppression = await cur.fetchone()
        assert suppression is not None
        records[key] = SimpleNamespace(id=suppression["id"], org_id=side.org_id)
    return records


register_builder("newsletter", _newsletter)
register_builder("marketing_suppression", _marketing_suppression)


# --- duplicate pairs (#63): two alike companies and a dismissal per side -------------------


async def _duplicate_dismissal(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        async with in_context(env.owner, org_id=side.org_id):
            ids = []
            for name in ("Exempel Bygg AB", "Exempel Bygg i Umeå AB"):
                cur = await env.owner.execute(
                    "insert into companies (organization_id, name, status) values (%s, %s, 'lead')"
                    " returning id",
                    (side.org_id, name),
                )
                row = await cur.fetchone()
                assert row is not None
                ids.append(row["id"])
            a, b = sorted(ids, key=str)
            cur = await env.owner.execute(
                "insert into duplicate_dismissals (organization_id, entity_type, record_a_id,"
                " record_b_id) values (%s, 'company', %s, %s) returning id",
                (side.org_id, a, b),
            )
            dismissal = await cur.fetchone()
        assert dismissal is not None
        records[key] = SimpleNamespace(id=dismissal["id"], a=a, b=b, org_id=side.org_id)
    return records


register_builder("duplicate_dismissal", _duplicate_dismissal)


# --- goals (#99): one live and one archived goal per side with the same name -------------


async def _org_goals(env: BuilderEnv, archived: bool) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        async with in_context(env.owner, org_id=side.org_id):
            cur = await env.owner.execute(
                "insert into org_goals (organization_id, name, period_start, period_end,"
                " target_amount_minor, deleted_at)"
                " values (%s, %s, '2026-07-01', '2027-06-30', 60000000,"
                " case when %s then now() end) returning id",
                (side.org_id, IDENTICAL_NAMES[0], archived),
            )
            row = await cur.fetchone()
        assert row is not None
        records[key] = SimpleNamespace(id=row["id"], org_id=side.org_id)
    return records


async def _org_goal(env: BuilderEnv) -> dict[str, Any]:
    return await _org_goals(env, archived=False)


async def _org_goal_archived(env: BuilderEnv) -> dict[str, Any]:
    return await _org_goals(env, archived=True)


register_builder("org_goal", _org_goal)
register_builder("org_goal_archived", _org_goal_archived)


# --- support access (#33): one active grant per side -----------------------------------


async def _support_grant(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        async with in_context(env.owner, org_id=side.org_id):
            cur = await env.owner.execute(
                "select user_id from memberships where organization_id = %s and role = 'admin'"
                " limit 1",
                (side.org_id,),
            )
            owner = await cur.fetchone()
            assert owner is not None
            # The grantee is not checked by the database (the API checks it against
            # PLATFORM_ADMIN_USER_IDS); the admin stands in for both.
            cur = await env.owner.execute(
                "insert into support_access_grants (organization_id, granted_to_user_id,"
                " granted_by_user_id, level, expires_at, reason)"
                " values (%s, %s, %s, 'read_only', now() + interval '2 hours', 'Isolation')"
                " returning id",
                (side.org_id, owner["user_id"], owner["user_id"]),
            )
            row = await cur.fetchone()
        assert row is not None
        records[key] = SimpleNamespace(id=row["id"], org_id=side.org_id)
    return records


register_builder("support_grant", _support_grant)


# --- synced meetings (#127): one meeting per side with the side's contact ----------------


async def _meeting(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        user = await create_user(env.owner)
        await add_member(env.owner, side.org_id, user, role="member")
        async with in_context(env.owner, user_id=user):
            cur = await env.owner.execute(
                "insert into mail_accounts (user_id, provider, email_address,"
                " provider_account_id, sync_locked_until)"
                " values (%s, 'microsoft', %s, %s, now() + interval '100 years') returning id",
                (user, f"kalender.{key}.{uuid.uuid4().hex[:6]}@example.com", uuid.uuid4().hex),
            )
            account = await cur.fetchone()
        assert account is not None
        async with in_context(env.owner, org_id=side.org_id, user_id=user):
            await env.owner.execute(
                "insert into mail_account_org_links (organization_id, mail_account_id, user_id,"
                " calendar_enabled) values (%s, %s, %s, false)",
                (side.org_id, account["id"], user),
            )
            cur = await env.owner.execute(
                "insert into calendar_events (organization_id, mail_account_id, external_id,"
                " subject, starts_at, ends_at) values (%s, %s, %s, %s,"
                " now() + interval '1 day', now() + interval '1 day 1 hour') returning id",
                (side.org_id, account["id"], uuid.uuid4().hex, IDENTICAL_NAMES[0]),
            )
            event = await cur.fetchone()
            assert event is not None
            await env.owner.execute(
                "insert into calendar_event_participants (organization_id, event_id, email,"
                " person_id) values (%s, %s, 'asa.oberg@example.com', %s)",
                (side.org_id, event["id"], side.person.id),
            )
        records[key] = SimpleNamespace(id=event["id"], org_id=side.org_id)
    return records


register_builder("meeting", _meeting)


# --- "Möte bokat" (#128): one pending stage suggestion per side for the side's deal ------


async def _stage_suggestion(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        async with in_context(env.owner, org_id=side.org_id):
            cur = await env.owner.execute(
                "insert into stage_suggestions (organization_id, deal_id, suggested_stage_id,"
                " source_type, source_key, meeting_starts_at)"
                " values (%s, %s, %s, 'calendar_event', %s, now() + interval '1 day')"
                " returning id",
                (side.org_id, side.deal.id, side.deal.stage_id, f"iso-{uuid.uuid4().hex}"),
            )
            row = await cur.fetchone()
        assert row is not None
        records[key] = SimpleNamespace(id=row["id"], org_id=side.org_id)
    return records


register_builder("stage_suggestion", _stage_suggestion)


# --- newsletter ESP sync (#141): one segment over a shared people view per side ----------


async def _newsletter_segment(env: BuilderEnv) -> dict[str, Any]:
    records = {}
    for key, side in (("a", env.a), ("b", env.b)):
        async with in_context(env.owner, org_id=side.org_id):
            cur = await env.owner.execute(
                "insert into saved_views (organization_id, object_type, name, visibility,"
                " config) values (%s, 'person', %s, 'organization', '{\"version\": 1}')"
                " returning id",
                (side.org_id, IDENTICAL_NAMES[0]),
            )
            view = await cur.fetchone()
            assert view is not None
            cur = await env.owner.execute(
                "insert into newsletter_segments (organization_id, name, saved_view_id)"
                " values (%s, %s, %s) returning id",
                (side.org_id, IDENTICAL_NAMES[0], view["id"]),
            )
            row = await cur.fetchone()
        assert row is not None
        records[key] = SimpleNamespace(id=row["id"], org_id=side.org_id, view_id=view["id"])
    return records


register_builder("newsletter_segment", _newsletter_segment)
