"""IMAP mailboxes (#126) between organizations and members: a mailbox is its owner's, it
feeds only the organizations it is linked to, and leaving the last organization removes
the link and deletes the stored password (audited). Against Postgres and GreenMail."""

import uuid
from collections.abc import Callable
from typing import Any

import pytest

from crm.core.config import Settings
from crm.core.db import Database
from crm.mail.imap.sync import poll_mailbox

from . import greenmail
from .conftest import AppConnection
from .tenancy import add_member, create_org, create_user, in_context, sign_in
from .test_imap_provider import (  # noqa: F401 - fixtures
    Locks,
    _contact,
    _form,
    cert,
    db,
    make_app,
    settings,
    signed_in,
)

pytestmark = pytest.mark.integration


@pytest.fixture
async def two_orgs(owner_conn: AppConnection, cert: Any) -> dict[str, Any]:  # noqa: F811
    """Saga is a member of A and B and connects her IMAP mailbox in A. Britt is a member of
    B only. Åsa is a contact of both, with the same address."""
    tag = uuid.uuid4().hex[:8]
    slug_a, slug_b = f"imap-a-{tag}", f"imap-b-{tag}"
    org_a = await create_org(owner_conn, "IMAP A", slug_a)
    org_b = await create_org(owner_conn, "IMAP B", slug_b)
    saga, britt, admin = [await create_user(owner_conn) for _ in range(3)]
    await add_member(owner_conn, org_a, saga)
    await add_member(owner_conn, org_b, saga)
    await add_member(owner_conn, org_b, britt)
    await add_member(owner_conn, org_a, admin, role="admin")
    box = greenmail.Mailbox.fresh(cert)
    box.create("Utkast", "Skickat")
    asa = f"asa.oberg.{tag}@example.com"
    return {
        "a": org_a,
        "b": org_b,
        "slug_a": slug_a,
        "slug_b": slug_b,
        "saga": saga,
        "britt": britt,
        "admin": admin,
        "box": box,
        "asa": asa,
        "contact_a": await _contact(owner_conn, org_a, "Åsa", asa),
        "contact_b": await _contact(owner_conn, org_b, "Åsa", asa),
    }


async def _count(conn: AppConnection, org: uuid.UUID, query: str, *params: Any) -> int:
    async with in_context(conn, org_id=org):
        cur = await conn.execute(query.encode(), params)
        row = await cur.fetchone()
        return int(row["n"]) if row else 0


async def test_the_mailbox_is_the_owners_and_feeds_only_the_organization_it_is_linked_to(
    make_app: Callable[..., Any],  # noqa: F811
    app_conn: AppConnection,
    owner_conn: AppConnection,
    db: Database,  # noqa: F811
    settings: Settings,  # noqa: F811
    two_orgs: dict[str, Any],
) -> None:
    w = two_orgs
    async with signed_in(make_app, app_conn, w["saga"]) as client:
        connected = await client.post(f"/api/o/{w['slug_a']}/mail/imap", json=_form(w["box"]))
        assert connected.status_code == 200, connected.text
        in_b = (await client.get(f"/api/o/{w['slug_b']}/mail/imap")).json()
        # Not linked in B: no draft there in the IMAP mailbox.
        draft_b = await client.post(
            f"/api/o/{w['slug_b']}/mail/drafts",
            json={
                "draft_id": str(uuid.uuid4()),
                "contact_id": str(w["contact_b"]),
                "to": [w["asa"]],
                "cc": [],
                "subject": "Hej",
                "body_text": "Hej Åsa!",
                "open_method": "outlook_web",
            },
        )
    account = connected.json()["account"]["id"]
    assert in_b["state"] == "connected_elsewhere" and in_b["linked_here"] is False
    assert draft_b.status_code == 409 and draft_b.json()["error"]["code"] == "mailbox_not_linked"
    assert w["box"].messages("Utkast") == []

    # Britt, in B, never sees or touches Saga's mailbox.
    async with signed_in(make_app, app_conn, w["britt"]) as client:
        card = (await client.get(f"/api/o/{w['slug_b']}/mail/imap")).json()
        sync = await client.post(f"/api/o/{w['slug_b']}/mail/imap/sync")
        disconnect = await client.post(f"/api/o/{w['slug_b']}/mail/imap/disconnect")
        password = await client.put(
            f"/api/o/{w['slug_b']}/mail/imap/password", json={"password": "gissning"}
        )
    assert card["state"] == "not_connected" and card["account"] is None
    assert sync.status_code == 409
    assert disconnect.status_code == 404
    assert password.status_code == 404
    assert w["box"].address not in str(card)

    # Mail to Åsa, a contact of both: stored for A only.
    w["box"].append(
        "Skickat",
        greenmail.message(from_=w["box"].address, to=w["asa"], subject="Medlemsavgift"),
        "\\Seen",
    )
    outcome = await poll_mailbox(db, settings, Locks(), uuid.UUID(account), w["saga"])
    assert outcome.status == "synced"
    stored = "select count(*) as n from email_messages where organization_id = %s"
    assert await _count(owner_conn, w["a"], stored, w["a"]) == 1
    assert await _count(owner_conn, w["b"], stored, w["b"]) == 0
    events = "select count(*) as n from outreach_events where organization_id = %s"
    assert await _count(owner_conn, w["b"], events, w["b"]) == 0

    # Britt cannot read A's sync state or Saga's password, even with SQL as the app role.
    async with in_context(app_conn, org_id=w["b"], user_id=w["britt"]):
        cur = await app_conn.execute(
            "select count(*) as n from imap_sync_states where mail_account_id = %s", (account,)
        )
        assert (await cur.fetchone())["n"] == 0
        cur = await app_conn.execute(
            "select count(*) as n from mail_account_credentials where mail_account_id = %s",
            (account,),
        )
        assert (await cur.fetchone())["n"] == 0


async def test_removing_the_member_unlinks_and_deletes_the_password(
    make_app: Callable[..., Any],  # noqa: F811
    app_conn: AppConnection,
    two_orgs: dict[str, Any],
) -> None:
    w = two_orgs
    async with signed_in(make_app, app_conn, w["saga"]) as client:
        connected = await client.post(f"/api/o/{w['slug_a']}/mail/imap", json=_form(w["box"]))
        assert connected.status_code == 200, connected.text
    account = uuid.UUID(connected.json()["account"]["id"])

    async with in_context(app_conn, org_id=w["a"]):
        cur = await app_conn.execute(
            "select id from memberships where organization_id = %s and user_id = %s",
            (w["a"], w["saga"]),
        )
        membership = (await cur.fetchone())["id"]
    async with signed_in(make_app, app_conn, w["admin"]) as client:
        await sign_in(app_conn, client, w["admin"])
        removed = await client.post(f"/api/o/{w['slug_a']}/members/{membership}/deactivate")
    assert removed.status_code == 200, removed.text

    async with in_context(app_conn, user_id=w["saga"]):
        cur = await app_conn.execute(
            "select count(*) as n from mail_account_credentials where mail_account_id = %s",
            (account,),
        )
        # The only organization it fed: the password is gone (crypto-shredding).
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
    assert entry["metadata"]["provider"] == "imap"
