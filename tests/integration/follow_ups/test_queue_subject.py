"""The last email's subject on Följ upp idag (#384): on the row ("Senast kontaktad: ... ·
E-post · ”{ämne}”") and in the side panel, as MAIL's visibility rules (#80) allow it for the
member looking: the owner of a source always, another member by the most permissive share
level among the message's sources. What a member typed when logging by hand is shown as
typed; a logged call's note stays off the row. Fictional data only (R2)."""

import uuid
from datetime import UTC, date, datetime
from typing import Any

import httpx
import pytest

from crm.core import clock
from integration.conftest import AppConnection
from integration.follow_ups.test_engine import World, build_world
from integration.follow_ups.test_outreach_log_api import as_user, slug_of
from integration.tenancy import in_context

pytestmark = pytest.mark.integration

# Thursday 3 December 2026, 09:00 in Stockholm.
THURSDAY = datetime(2026, 12, 3, 8, 0, tzinfo=UTC)
SENT = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
SUBJECT = "Offert på takarbete, Åkesson"


@pytest.fixture
async def world(owner_conn: AppConnection) -> World:
    return await build_world(owner_conn, "Ämnesrad AB")


async def _id(owner: AppConnection, query: str, params: tuple[Any, ...]) -> uuid.UUID:
    cur = await owner.execute(query.encode(), params)
    row = await cur.fetchone()
    assert row is not None
    found: uuid.UUID = row["id"]
    return found


async def mailbox(owner: AppConnection, world: World, user: uuid.UUID, level: str) -> uuid.UUID:
    """A mailbox of `user`, linked to the organization at share level `level`. Locked for
    good: never synced (the sync tick takes the first due mailboxes of the shared test
    database)."""
    async with in_context(owner, user_id=user):
        account = await _id(
            owner,
            "insert into mail_accounts (user_id, provider, email_address, provider_account_id,"
            " sync_locked_until) values (%s, 'microsoft', %s, %s, now() + interval '100 years')"
            " returning id",
            (user, f"m.{uuid.uuid4().hex[:8]}@example.com", uuid.uuid4().hex),
        )
    async with in_context(owner, org_id=world.org, user_id=user):
        await owner.execute(
            "insert into mail_account_org_links (organization_id, mail_account_id, user_id,"
            " share_level) values (%s, %s, %s, %s)",
            (world.org, account, user, level),
        )
    return account


async def set_level(owner: AppConnection, world: World, account: uuid.UUID, level: str) -> None:
    async with in_context(owner, org_id=world.org):
        await owner.execute(
            "update mail_account_org_links set share_level = %s"
            " where organization_id = %s and mail_account_id = %s",
            (level, world.org, account),
        )


async def sent_mail(
    owner: AppConnection,
    world: World,
    sources: list[tuple[uuid.UUID, uuid.UUID]],
    *,
    source: str = "graph",
) -> uuid.UUID:
    """An email to Anna found in the mailboxes `sources` ((user, account) pairs), and the
    outreach event send detection records for it. The event carries a copy of the subject,
    as send detection stores it."""
    org = world.org
    async with in_context(owner, org_id=org):
        message = await _id(
            owner,
            "insert into email_messages (organization_id, dedupe_key, conversation_id,"
            " direction, subject, body_preview, body_text, from_address, from_name, sent_at)"
            " values (%s, %s, 'conv-1', 'outbound', %s, 'Hej Anna', 'Hej Anna, här kommer"
            " offerten.', 'saljare@example.com', 'Säljare', %s) returning id",
            (org, f"<{uuid.uuid4().hex}@exempel.example>", SUBJECT, SENT),
        )
        await owner.execute(
            "insert into email_participants (organization_id, email_message_id, role, address,"
            " display_name, contact_id, matched_by)"
            " values (%s, %s, 'to', 'anna.akesson@exempel.test', 'Anna Åkesson', %s, 'contact')",
            (org, message, world.anna),
        )
        for user, account in sources:
            await owner.execute(
                "insert into email_message_sources (organization_id, email_message_id,"
                " mail_account_id, user_id, provider_message_id, folder_id)"
                " values (%s, %s, %s, %s, %s, 'sentitems')",
                (org, message, account, user, uuid.uuid4().hex),
            )
        await owner.execute(
            "insert into outreach_events (organization_id, contact_id, type, channel,"
            " recipient_role, occurred_at, source, user_id, email_message_id, subject)"
            " values (%s, %s, 'sent', 'email', 'to', %s, %s, %s, %s, %s)",
            (org, world.anna, SENT, source, sources[0][0], message, SUBJECT),
        )
    return message


async def logged(
    owner: AppConnection, world: World, channel: str, subject: str, day: int = 2
) -> None:
    """An outreach a member logged by hand, with what they typed."""
    async with in_context(owner, org_id=world.org):
        await owner.execute(
            "insert into outreach_events (organization_id, contact_id, type, channel,"
            " recipient_role, occurred_at, source, user_id, subject)"
            " values (%s, %s, 'sent', %s, 'to', %s, 'manual', %s, %s)",
            (
                world.org,
                world.anna,
                channel,
                datetime(2026, 12, day, 9, tzinfo=UTC),
                world.member,
                subject,
            ),
        )


class Viewer:
    def __init__(self, client: httpx.AsyncClient, slug: str, world: World) -> None:
        self.client = client
        self.base = f"/api/o/{slug}"
        self.world = world

    async def row_subject(self) -> str | None:
        with clock.freeze(THURSDAY):
            response = await self.client.get(f"{self.base}/follow-ups/queue")
        assert response.status_code == 200, response.text
        (row,) = [r for s in response.json()["sections"] for r in s["rows"]]
        assert row["contact"]["id"] == str(self.world.anna)
        assert row["last_contact"] is not None
        subject: str | None = row["last_contact"]["subject"]
        return subject

    async def panel_subjects(self) -> list[str | None]:
        response = await self.client.get(
            f"{self.base}/follow-ups/queue/contacts/{self.world.anna}/recent"
        )
        assert response.status_code == 200, response.text
        return [event["subject"] for event in response.json()["outreach"]]


@pytest.fixture
async def viewer(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> Viewer:
    """`world.member` looking at their queue, with one follow-up for Anna due today."""
    async with in_context(owner_conn, org_id=world.org):
        await owner_conn.execute(
            "insert into follow_ups (organization_id, contact_id, owner_user_id, kind,"
            " attempt_number, due_date, original_due_date)"
            " values (%s, %s, %s, 'no_reply', 1, %s, %s)",
            (world.org, world.anna, world.member, date(2026, 12, 3), date(2026, 12, 3)),
        )
    await as_user(app_conn, client, world.member)
    return Viewer(client, await slug_of(owner_conn, world.org), world)


@pytest.mark.parametrize(
    ("level", "shown"), [("metadata", None), ("subject", SUBJECT), ("full", SUBJECT)]
)
async def test_another_members_mail_shows_its_subject_by_their_share_level(
    viewer: Viewer, owner_conn: AppConnection, world: World, level: str, shown: str | None
) -> None:
    account = await mailbox(owner_conn, world, world.other_member, level)
    await sent_mail(owner_conn, world, [(world.other_member, account)])

    assert await viewer.row_subject() == shown
    assert await viewer.panel_subjects() == [shown]


async def test_changing_the_share_level_applies_on_the_next_load(
    viewer: Viewer, owner_conn: AppConnection, world: World
) -> None:
    account = await mailbox(owner_conn, world, world.other_member, "subject")
    await sent_mail(owner_conn, world, [(world.other_member, account)])
    assert await viewer.row_subject() == SUBJECT

    await set_level(owner_conn, world, account, "metadata")
    assert await viewer.row_subject() is None
    assert await viewer.panel_subjects() == [None]


async def test_the_sender_always_sees_their_own_subject(
    viewer: Viewer, owner_conn: AppConnection, world: World
) -> None:
    account = await mailbox(owner_conn, world, world.member, "metadata")
    await sent_mail(owner_conn, world, [(world.member, account)], source="imap")

    assert await viewer.row_subject() == SUBJECT
    assert await viewer.panel_subjects() == [SUBJECT]


async def test_the_most_permissive_of_several_sources_applies(
    viewer: Viewer, owner_conn: AppConnection, world: World
) -> None:
    hidden = await mailbox(owner_conn, world, world.other_member, "metadata")
    shared = await mailbox(owner_conn, world, world.admin, "subject")
    await sent_mail(owner_conn, world, [(world.other_member, hidden), (world.admin, shared)])

    assert await viewer.row_subject() == SUBJECT


async def test_a_synced_event_without_its_message_shows_no_subject(
    viewer: Viewer, owner_conn: AppConnection, world: World
) -> None:
    # The copy on the event is the mail's subject line: never shown without the message.
    async with in_context(owner_conn, org_id=world.org):
        await owner_conn.execute(
            "insert into outreach_events (organization_id, contact_id, type, channel,"
            " recipient_role, occurred_at, source, subject)"
            " values (%s, %s, 'sent', 'email', 'to', %s, 'graph', %s)",
            (world.org, world.anna, SENT, SUBJECT),
        )

    assert await viewer.row_subject() is None
    assert await viewer.panel_subjects() == [None]


async def test_a_logged_email_shows_what_was_typed_and_a_calls_note_stays_off_the_row(
    viewer: Viewer, owner_conn: AppConnection, world: World
) -> None:
    await logged(owner_conn, world, "email", "Skickade broschyren", day=1)
    assert await viewer.row_subject() == "Skickade broschyren"

    await logged(owner_conn, world, "phone", "Ringer tillbaka efter jul", day=2)
    assert await viewer.row_subject() is None
    # The side panel lists both, each with what the member typed.
    assert await viewer.panel_subjects() == ["Ringer tillbaka efter jul", "Skickade broschyren"]
