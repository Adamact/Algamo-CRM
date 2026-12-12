"""Fictional outreach for the funnel tests (#98): companies, contacts, outreach events,
follow-ups and deals that move through the stages of the Försäljning template."""

import uuid
from datetime import UTC, datetime
from typing import Any

from crm.core.db import Database
from crm.kunder.templates import seed_kunder_defaults
from crm.tenant.tx import system_tx
from integration.conftest import AppConnection, HarnessDatabase
from integration.tenancy import in_context
from integration.test_members import Org, make_org


def at(day: str, hour: int = 10) -> datetime:
    """A November or December 2026 day at `hour` in Stockholm (UTC+1 in winter)."""
    return datetime.fromisoformat(f"{day}T{hour - 1:02d}:00:00").replace(tzinfo=UTC)


async def seeded_org(owner: AppConnection, database: HarnessDatabase, name: str) -> Org:
    org = await make_org(owner, name)
    db = Database(database.app_url, max_size=1)
    await db.open()
    try:
        async with system_tx(db, org.id) as conn:
            await seed_kunder_defaults(conn, org.id, "sales_b2b")
    finally:
        await db.close()
    return org


async def stages(owner: AppConnection, org: Org) -> dict[str, dict[str, Any]]:
    """The default pipeline's stages by key."""
    async with in_context(owner, org_id=org.id):
        cur = await owner.execute(
            "select s.id, s.key, s.pipeline_id, s.funnel_step from pipeline_stages s"
            " join pipelines p on p.id = s.pipeline_id where p.organization_id = %s"
            " and p.is_default",
            (org.id,),
        )
        return {row["key"]: dict(row) for row in await cur.fetchall()}


class World:
    """Writes as the owner connection with the organization set (row-level security)."""

    def __init__(self, owner: AppConnection, org: Org) -> None:
        self.owner = owner
        self.org = org
        self.stages: dict[str, dict[str, Any]] = {}

    async def load(self) -> "World":
        self.stages = await stages(self.owner, self.org)
        return self

    async def _one(self, query: str, params: tuple[Any, ...], user: uuid.UUID | None = None) -> Any:
        async with in_context(self.owner, org_id=self.org.id, user_id=user):
            cur = await self.owner.execute(query, params)
            row = await cur.fetchone()
        return row["id"] if row else None

    async def company(
        self,
        name: str,
        *,
        lead_source: str | None = None,
        created: datetime | None = None,
        owner_user: uuid.UUID | None = None,
    ) -> uuid.UUID:
        found: uuid.UUID = await self._one(
            "insert into companies (organization_id, name, status, lead_source, created_at,"
            " owner_user_id) values (%s, %s, (select value from field_options"
            " where organization_id = %s and object_type = 'company' and field_key = 'status'"
            " order by position limit 1), %s, coalesce(%s, now()), %s) returning id",
            (self.org.id, name, self.org.id, lead_source, created, owner_user),
        )
        return found

    async def person(
        self, first: str, company: uuid.UUID | None, created: datetime | None = None
    ) -> uuid.UUID:
        found: uuid.UUID = await self._one(
            "insert into people (organization_id, first_name, last_name, company_id,"
            " outreach_status, created_at) values (%s, %s, 'Öberg', %s, 'contacted',"
            " coalesce(%s, now())) returning id",
            (self.org.id, first, company, created),
        )
        return found

    async def event(
        self,
        kind: str,
        contact: uuid.UUID,
        company: uuid.UUID | None,
        when: datetime,
        *,
        user: uuid.UUID | None = None,
        cc: bool = False,
        voided: bool = False,
        fulfilled: uuid.UUID | None = None,
    ) -> uuid.UUID:
        found: uuid.UUID = await self._one(
            "insert into outreach_events (organization_id, contact_id, company_id, user_id,"
            " type, recipient_role, occurred_at, source, fulfilled_follow_up_id, voided_at)"
            " values (%s, %s, %s, %s, %s, %s, %s, 'manual', %s,"
            " case when %s then now() end) returning id",
            (
                self.org.id,
                contact,
                company,
                user or self.org.member,
                kind,
                ("cc" if cc else "to") if kind == "sent" else None,
                when,
                fulfilled,
                voided,
            ),
        )
        return found

    async def follow_up(self, contact: uuid.UUID, attempt: int) -> uuid.UUID:
        """An automatic follow-up already answered by a send (the send that fulfils it)."""
        found: uuid.UUID = await self._one(
            "insert into follow_ups (organization_id, contact_id, owner_user_id, kind,"
            " attempt_number, due_date, original_due_date, status, resolution)"
            " values (%s, %s, %s, 'no_reply', %s, '2026-12-01', '2026-12-01', 'done', 'sent')"
            " returning id",
            (self.org.id, contact, self.org.member, attempt),
        )
        return found

    async def deal(
        self,
        name: str,
        stage_keys: list[str],
        *,
        company: uuid.UUID | None = None,
        contact: uuid.UUID | None = None,
    ) -> uuid.UUID:
        """A deal created in the first stage and moved through the others, one transaction
        per move, as the member (the board's way)."""
        first = self.stages[stage_keys[0]]
        deal: uuid.UUID = await self._one(
            "insert into deals (organization_id, name, pipeline_id, stage_id, company_id,"
            " primary_contact_id, currency, position) values (%s, %s, %s, %s, %s, %s, 'SEK',"
            " 'a0') returning id",
            (self.org.id, name, first["pipeline_id"], first["id"], company, contact),
            user=self.org.member,
        )
        for key in stage_keys[1:]:
            async with in_context(self.owner, org_id=self.org.id, user_id=self.org.member):
                await self.owner.execute(
                    "update deals set stage_id = %s where organization_id = %s and id = %s",
                    (self.stages[key]["id"], self.org.id, deal),
                )
        return deal


async def november(world: World) -> dict[str, uuid.UUID]:
    """The issue's fixture: 10 companies contacted in November 2026; 4 replied, 3 reached
    a meeting, 2 an offert and 1 is a customer. Around it: what must not count."""
    ids: dict[str, uuid.UUID] = {}
    sources = ["google_search", "google_search", "linkedin", "referral", None]
    for n in range(1, 11):
        company = await world.company(f"Bolag {n} AB", lead_source=sources[n % 5])
        contact = await world.person(f"Kontakt{n}", company)
        ids[f"c{n}"], ids[f"p{n}"] = company, contact
        await world.event("sent", contact, company, at(f"2026-11-{n + 2:02d}"))
    # 1: a customer without a logged reply (still counts in Svarat).
    await world.deal("Affär 1", ["meeting_booked", "quote_sent", "won"], company=ids["c1"])
    # 2: Möte → Offert → Förlorad still counts in Möte and Offert.
    await world.event("reply", ids["p2"], ids["c2"], at("2026-11-10"))
    await world.deal("Affär 2", ["meeting_booked", "quote_sent", "lost"], company=ids["c2"])
    # 3: a reply and a meeting; 4: a reply only.
    await world.event("reply", ids["p3"], ids["c3"], at("2026-11-12"))
    await world.deal("Affär 3", ["contacted", "meeting_booked"], company=ids["c3"])
    await world.event("reply", ids["p4"], ids["c4"], at("2026-11-20"))
    # 5-7: an auto-reply, a bounce and a voided reply do not count.
    await world.event("auto_reply", ids["p5"], ids["c5"], at("2026-11-08"))
    await world.event("bounce", ids["p6"], ids["c6"], at("2026-11-09"))
    await world.event("reply", ids["p7"], ids["c7"], at("2026-11-12"), voided=True)
    # 8: a deal that never got past Kontaktad.
    await world.deal("Affär 8", ["new_lead", "contacted"], company=ids["c8"])

    # Not in the cohort: first contacted in October (a reply in November does not bring it
    # in), first contacted in December, only ever Cc'd, and in the Papperskorg.
    october = await world.company("Oktober AB")
    who = await world.person("Okt", october)
    await world.event("sent", who, october, at("2026-10-20"))
    await world.event("sent", who, october, at("2026-11-05"))
    await world.event("reply", who, october, at("2026-11-06"))
    december = await world.company("December AB")
    who = await world.person("Dec", december)
    await world.event("sent", who, december, at("2026-12-01"))
    copied = await world.company("Kopia AB")
    who = await world.person("Kopia", copied)
    await world.event("sent", who, copied, at("2026-11-05"), cc=True)
    removed = await world.company("Borttaget AB")
    who = await world.person("Bort", removed)
    await world.event("sent", who, removed, at("2026-11-05"))
    async with in_context(world.owner, org_id=world.org.id):
        await world.owner.execute(
            "update companies set deleted_at = now() where id = %s", (removed,)
        )
        await world.owner.execute("update people set deleted_at = now() where id = %s", (who,))
    return ids


async def volume(owner: AppConnection, database: HarnessDatabase) -> Org:
    """5,000 companies with a contact each, 50,000 outreach events over 2026 and 500 deals
    in Möte bokat: the issue's volume for the response time."""
    org = await seeded_org(owner, database, "Volym AB")
    world = await World(owner, org).load()
    meeting = world.stages["meeting_booked"]
    async with in_context(owner, org_id=org.id, user_id=org.member):
        await owner.execute(
            "insert into companies (organization_id, name, status, lead_source)"
            " select %(org)s, 'Volym ' || n, (select value from field_options"
            "   where organization_id = %(org)s and object_type = 'company'"
            "   and field_key = 'status' order by position limit 1),"
            " (array['google_search', 'linkedin', null])[1 + n %% 3]"
            " from generate_series(1, 5000) n",
            {"org": org.id},
        )
        await owner.execute(
            "insert into people (organization_id, first_name, company_id, outreach_status)"
            " select %s, 'Person', id, 'contacted' from companies where organization_id = %s",
            (org.id, org.id),
        )
        # Ten events per contact over 2026: sends, replies, auto-replies.
        await owner.execute(
            "insert into outreach_events (organization_id, contact_id, company_id, user_id,"
            " type, recipient_role, occurred_at, source)"
            " select %(org)s, p.id, p.company_id, %(user)s,"
            " case when k %% 4 = 3 then 'reply' when k %% 7 = 6 then 'auto_reply'"
            "   else 'sent' end,"
            " case when k %% 4 = 3 or k %% 7 = 6 then null else 'to' end,"
            " '2026-01-01'::timestamptz + ((hashtext(p.id::text) & 255) + k * 9)"
            "   * interval '1 day', 'manual'"
            " from people p cross join generate_series(0, 9) k"
            " where p.organization_id = %(org)s",
            {"org": org.id, "user": org.member},
        )
        await owner.execute(
            "insert into deals (organization_id, name, pipeline_id, stage_id, company_id,"
            " currency, position)"
            " select %s, 'Affär', %s, %s, id, 'SEK', 'a0' from companies"
            " where organization_id = %s and name like '%%5'",
            (org.id, meeting["pipeline_id"], meeting["id"], org.id),
        )
        cur = await owner.execute(
            "select count(*) as n from outreach_events where organization_id = %s", (org.id,)
        )
        row = await cur.fetchone()
    assert row is not None and row["n"] == 50_000
    await owner.execute(
        "analyze companies, people, outreach_events, deals, deal_stage_transitions, pipeline_stages"
    )
    return org
