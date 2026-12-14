"""Gmail mailboxes (#125) between organizations and members: a mailbox is its owner's, it
feeds only the organizations it is linked to, its messages match only those
organizations' people, and leaving the last organization removes the link and deletes the
tokens (audited). Against Postgres, with Google faked."""

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from crm.core.config import Settings
from crm.core.db import Database
from crm.mail.google.sync import sync_mailbox

from .conftest import AppConnection
from .gmail_fake import FakeGoogle
from .tenancy import add_member, create_org, create_user, in_context, sign_in
from .test_gmail_sync import (  # noqa: F401 - fixtures
    connect,
    contact,
    db,
    google,
    make_app,
    settings,
    signed_in,
)

pytestmark = pytest.mark.integration


@pytest.fixture
async def two_orgs(owner_conn: AppConnection) -> dict[str, Any]:
    """Saga is a member of A and B and connects her Gmail in A. Britt is a member of B
    only. Åsa is a contact of both, with the same address."""
    tag = uuid.uuid4().hex[:8]
    slug_a, slug_b = f"gmail-a-{tag}", f"gmail-b-{tag}"
    org_a = await create_org(owner_conn, "Gmail A", slug_a)
    org_b = await create_org(owner_conn, "Gmail B", slug_b)
    saga, britt, admin = [await create_user(owner_conn) for _ in range(3)]
    await add_member(owner_conn, org_a, saga)
    await add_member(owner_conn, org_b, saga)
    await add_member(owner_conn, org_b, britt)
    await add_member(owner_conn, org_a, admin, role="admin")
    asa = f"asa.oberg.{tag}@example.com"
    return {
        "a": org_a,
        "b": org_b,
        "slug_a": slug_a,
        "slug_b": slug_b,
        "saga": saga,
        "britt": britt,
        "admin": admin,
        "asa": asa,
        "contact_a": await contact(owner_conn, org_a, "Åsa", asa),
        "contact_b": await contact(owner_conn, org_b, "Åsa", asa),
    }


async def _count(conn: AppConnection, org: uuid.UUID, query: str, *params: Any) -> int:
    async with in_context(conn, org_id=org):
        cur = await conn.execute(query.encode(), params)
        row = await cur.fetchone()
    assert row is not None
    return int(row["n"])


async def test_a_mailbox_linked_in_a_matches_only_a_and_is_invisible_in_b(
    make_app: Callable[..., Any],  # noqa: F811
    app_conn: AppConnection,
    owner_conn: AppConnection,
    db: Database,  # noqa: F811
    settings: Settings,  # noqa: F811
    google: FakeGoogle,  # noqa: F811
    two_orgs: dict[str, Any],
) -> None:
    w = two_orgs
    async with signed_in(make_app, app_conn, w["saga"]) as (client, _app):
        account = (await connect(client, w["slug_a"]))["account"]["id"]
        # In B, where it is not linked, Saga sees her own mailbox as "connected elsewhere".
        in_b = (await client.get(f"/api/o/{w['slug_b']}/mail/google")).json()
    assert (in_b["state"], in_b["linked_here"], in_b["link_id"]) == (
        "connected_elsewhere",
        False,
        None,
    )

    # Britt, in B, never sees or touches Saga's mailbox.
    async with signed_in(make_app, app_conn, w["britt"]) as (client, _app):
        card = (await client.get(f"/api/o/{w['slug_b']}/mail/google")).json()
        sync = await client.post(f"/api/o/{w['slug_b']}/mail/google/sync")
        disconnect = await client.post(f"/api/o/{w['slug_b']}/mail/google/disconnect")
        link = await client.post(f"/api/o/{w['slug_b']}/mail/google/link")
    assert card["state"] == "not_connected" and card["account"] is None
    assert sync.status_code == 409
    assert disconnect.status_code == 404
    assert link.status_code == 404
    assert google.address not in str(card)

    # Mail to and from Åsa, a contact of both: stored and matched for A only.
    sent = google.add(
        sender=google.address, to=[w["asa"]], subject="Medlemsavgift", labels=("SENT",)
    )
    google.add(
        sender=w["asa"],
        to=[google.address],
        subject="SV: Medlemsavgift",
        labels=("INBOX",),
        in_reply_to=sent.headers["Message-ID"],
    )
    outcome = await sync_mailbox(db, settings, uuid.UUID(account), w["saga"])
    assert outcome.status == "synced"
    stored = "select count(*) as n from email_messages where organization_id = %s"
    assert await _count(owner_conn, w["a"], stored, w["a"]) == 2
    assert await _count(owner_conn, w["b"], stored, w["b"]) == 0
    events = "select count(*) as n from outreach_events where organization_id = %s"
    assert await _count(owner_conn, w["a"], events, w["a"]) >= 2
    assert await _count(owner_conn, w["b"], events, w["b"]) == 0
    status = "select outreach_status as n from people where id = %s"
    async with in_context(owner_conn, org_id=w["b"]):
        cur = await owner_conn.execute(status.encode(), (w["contact_b"],))
        assert (await cur.fetchone())["n"] == "not_contacted"

    # Britt cannot read Saga's sync state or tokens, even with SQL as the app role.
    async with in_context(app_conn, org_id=w["b"], user_id=w["britt"]):
        for table in ("gmail_sync_states", "mail_account_credentials", "mail_accounts"):
            column = "id" if table == "mail_accounts" else "mail_account_id"
            cur = await app_conn.execute(
                f"select count(*) as n from {table} where {column} = %s",  # noqa: S608
                (account,),
            )
            assert (await cur.fetchone())["n"] == 0, table
        cur = await app_conn.execute(
            "select count(*) as n from mail_account_org_links where mail_account_id = %s",
            (account,),
        )
        assert (await cur.fetchone())["n"] == 0

    # Saga uses it in B too: from then on B stores its own copy, matched to B's Åsa.
    async with signed_in(make_app, app_conn, w["saga"]) as (client, _app):
        linked = (await client.post(f"/api/o/{w['slug_b']}/mail/google/link")).json()
    assert (linked["state"], linked["linked_here"]) == ("connected", True)
    google.add(sender=w["asa"], to=[google.address], subject="Till båda", labels=("INBOX",))
    assert (await sync_mailbox(db, settings, uuid.UUID(account), w["saga"])).status == "synced"
    assert await _count(owner_conn, w["b"], stored, w["b"]) == 1
    participants = (
        "select count(*) as n from email_participants"
        " where organization_id = %s and contact_id = %s"
    )
    assert await _count(owner_conn, w["b"], participants, w["b"], w["contact_b"]) == 1


async def test_removing_the_member_unlinks_and_deletes_the_tokens(
    make_app: Callable[..., Any],  # noqa: F811
    app_conn: AppConnection,
    google: FakeGoogle,  # noqa: F811
    two_orgs: dict[str, Any],
) -> None:
    w = two_orgs
    async with signed_in(make_app, app_conn, w["saga"]) as (client, _app):
        account = uuid.UUID((await connect(client, w["slug_a"]))["account"]["id"])

    async with in_context(app_conn, org_id=w["a"]):
        cur = await app_conn.execute(
            "select id from memberships where organization_id = %s and user_id = %s",
            (w["a"], w["saga"]),
        )
        membership = (await cur.fetchone())["id"]
    async with signed_in(make_app, app_conn, w["admin"]) as (client, _app):
        await sign_in(app_conn, client, w["admin"])
        removed = await client.post(f"/api/o/{w['slug_a']}/members/{membership}/deactivate")
    assert removed.status_code == 200, removed.text

    async with in_context(app_conn, user_id=w["saga"]):
        cur = await app_conn.execute(
            "select count(*) as n from mail_account_credentials where mail_account_id = %s",
            (account,),
        )
        # The only organization it fed: the tokens are gone (crypto-shredding).
        assert (await cur.fetchone())["n"] == 0
        cur = await app_conn.execute(
            "select status, status_reason from mail_accounts where id = %s", (account,)
        )
        row = await cur.fetchone()
    assert row is not None
    assert (row["status"], row["status_reason"]) == ("disconnected", "member_removed")
    async with in_context(app_conn, org_id=w["a"]):
        cur = await app_conn.execute(
            "select actor_user_id, metadata from audit_log where organization_id = %s"
            " and action = 'mail_account.unlinked'",
            (w["a"],),
        )
        (entry,) = await cur.fetchall()
    assert entry["actor_user_id"] == w["admin"]
    assert entry["metadata"]["reason"] == "member_removed"
    assert entry["metadata"]["provider"] == "google"
