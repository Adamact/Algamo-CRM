"""Seeder `follow_ups` (#100): every Uppföljning scenario on fictional data, in each demo
organization, through the engine and action services (not raw inserts), so history,
notifications and the queue's rules are exercised exactly as in production.

The scenarios are dated around the seed's **today**: the first working day of the
organization's calendar on or after the base date (Friday 2 January 2026, since
1 January is a public holiday). The clock is frozen there while they are built.

- A sequence crossing Julafton and Nyårsafton: an outreach on 19 December, its first
  follow-up done, the second one due after the holidays.
- One follow-up two working days overdue, one due today and three upcoming.
- A `final_review` (every attempt used), and an `auto_reply` and a `bounce` signal.
- A snoozed and a skipped follow-up.
- A replied sequence, and a colleague's reply closing another contact's sequence at the
  same company.
- A manual follow-up on a deal with no contact, and a manual outreach that was voided.
- Tasks due today and overdue, one linked to a company in the Papperskorg.
- Notifications, one read and one unread (besides those the engine sends).
- Every lead source on at least one company, so Per källa has a row for each.
- A season goal for the sponsorship pipeline, about 60 % secured (#99).
- In an organization with a former member, open items still owned by that member.

`--size large` adds 2,000 open manual follow-ups and 5,000 deals per organization for
the performance checks of #90, #97 and #98, with plain inserts.

Re-running without --reset changes nothing: an organization that has the marker outreach
(subject `Demo: …`) is skipped.
"""

from datetime import UTC, date, datetime, time, timedelta
from types import SimpleNamespace
from uuid import UUID
from zoneinfo import ZoneInfo

from crm.core import clock
from crm.dashboard import goals
from crm.follow_ups import actions, engine
from crm.notifications.service import NewNotification, notify
from crm.seed.runner import SeedContext, Seeder, SeedError
from crm.tenant.tx import Connection

MARK = "Demo: "
LARGE_FOLLOW_UPS = 2_000
LARGE_DEALS = 5_000
# Contacts the email_activity seeder uses come first by id; start after them.
SKIP_CONTACTS = 4


def _at(day: date, zone: ZoneInfo, hour: int = 10) -> datetime:
    return datetime.combine(day, time(hour), zone).astimezone(UTC)


async def _one(conn: Connection, query: str, params: tuple[object, ...]) -> dict | None:
    cur = await conn.execute(query.encode(), params)
    return await cur.fetchone()


async def _all(conn: Connection, query: str, params: tuple[object, ...]) -> list[dict]:
    cur = await conn.execute(query.encode(), params)
    return list(await cur.fetchall())


async def _open_follow_up(conn: Connection, org_id: UUID, contact_id: UUID) -> dict:
    row = await _one(
        conn,
        "select * from follow_ups where organization_id = %s and contact_id = %s"
        " and status = 'open' and kind <> 'manual' and deleted_at is null",
        (org_id, contact_id),
    )
    if row is None:
        raise SeedError(f"the engine opened no follow-up for contact {contact_id}")
    return row


class _Org:
    """One organization's scenario builder: its calendar, a member acting, its contacts."""

    def __init__(self, ctx: SeedContext, key: str, org_id: UUID) -> None:
        self.ctx = ctx
        self.conn = ctx.conn
        self.key = key
        self.id = org_id

    async def load(self) -> bool:
        cal = await engine.org_calendar_at(self.conn, self.id, self.ctx.base_date)
        self.zone = ZoneInfo(cal.timezone)
        self.cal = cal.calendar
        rules = (await engine.get_follow_up_settings(self.conn, self.id)).rules
        self.wait = rules.first_wait_working_days
        day = self.ctx.base_date.astimezone(self.zone).date()
        while not self.cal.is_working_day(day):
            day += timedelta(days=1)
        self.today = day
        actor = await _one(
            self.conn,
            "select m.user_id from memberships m where m.organization_id = %s"
            " and m.status = 'active' and m.role in ('owner', 'admin')"
            " order by case m.role when 'owner' then 0 else 1 end, m.joined_at, m.user_id"
            " limit 1",
            (self.id,),
        )
        if actor is None:
            return False
        self.actor: UUID = actor["user_id"]
        # Contacts at a company with an address, not "Kontakta inte"; two share a company
        # (the colleague's reply).
        self.contacts = await _all(
            self.conn,
            "select p.id, p.company_id from people p where p.organization_id = %s"
            " and p.deleted_at is null and p.company_id is not null and not p.do_not_contact"
            " and exists (select 1 from person_emails e where e.organization_id = p.organization_id"
            "  and e.person_id = p.id and e.deleted_at is null)"
            " order by p.id offset %s",
            (self.id, SKIP_CONTACTS),
        )
        return len(self.contacts) >= 14

    def at(self, day: date, hour: int = 10) -> datetime:
        return _at(day, self.zone, hour)

    def sent_for_due(self, due: date) -> datetime:
        """The outreach time whose first follow-up falls due on `due`."""
        return self.at(self.cal.subtract_working_days(due, self.wait), 9)

    async def send(self, contact: dict, when: datetime, subject: str) -> UUID:
        with clock.freeze(when):
            return await engine.record_outreach_sent(
                self.conn,
                self.id,
                contact_id=contact["id"],
                occurred_at=when,
                actor_user_id=self.actor,
                subject=MARK + subject,
            )

    async def complete(self, follow_up: dict, on: date) -> None:
        with clock.freeze(self.at(on, 11)):
            await actions.complete(
                self.conn,
                self.id,
                follow_up["id"],
                actor_user_id=self.actor,
                expected_updated_at=None,
                channel="email",
            )


async def _scenarios(o: _Org) -> None:
    # Two contacts at the same company for the colleague's reply, set aside first.
    pair = next(
        (
            (a, b)
            for i, a in enumerate(o.contacts)
            for b in o.contacts[i + 1 :]
            if a["company_id"] == b["company_id"]
        ),
        None,
    )
    reserved = [x["id"] for x in pair] if pair else []
    c = iter([x for x in o.contacts if x["id"] not in reserved])
    today = o.today

    # Julafton and Nyårsafton: the first follow-up of an outreach on 19 December is done
    # on its due date; the next one waits out the holidays.
    julafton = next(c)
    await o.send(julafton, o.at(date(2025, 12, 19), 9), "Inför nästa säsong")
    first = await _open_follow_up(o.conn, o.id, julafton["id"])
    await o.complete(first, first["due_date"])

    # Two working days overdue, due today, three upcoming.
    await o.send(next(c), o.sent_for_due(o.cal.subtract_working_days(today, 2)), "Offert")
    await o.send(next(c), o.sent_for_due(today), "Uppföljning av mötet")
    for ahead in (1, 3, 6):
        await o.send(next(c), o.sent_for_due(o.cal.add_working_days(today, ahead)), "Förslag")

    # Every attempt used: a final review.
    final = next(c)
    day = o.cal.subtract_working_days(today, o.wait * 6)
    await o.send(final, o.at(day, 9), "Samarbete 2026")
    for _ in range(10):
        row = await _open_follow_up(o.conn, o.id, final["id"])
        if row["kind"] == "final_review":
            break
        await o.complete(row, row["due_date"])

    # Signals: an out-of-office reply and a bounce mark the open follow-up.
    for kind in ("auto_reply", "bounce"):
        contact = next(c)
        sent = o.sent_for_due(o.cal.add_working_days(today, 2))
        await o.send(contact, sent, "Inbjudan")
        with clock.freeze(sent + timedelta(hours=2)):
            # The mail sync's way in: a classified inbound message becomes this event.
            event = await engine._insert_event(
                o.conn,
                o.id,
                event_type=kind,
                contact_id=contact["id"],
                deal_id=None,
                occurred_at=sent + timedelta(hours=1),
                channel="email",
                source="graph",
                recipient_role=None,
                subject=None,
                actor_user_id=None,
                fulfilled_follow_up_id=None,
            )
            await engine.apply_outreach_event(o.conn, o.id, event)

    # Snoozed to next week, and skipped to the end of the sequence.
    with clock.freeze(o.at(today, 12)):
        snoozed = next(c)
        await o.send(snoozed, o.sent_for_due(today), "Prisförslag")
        row = await _open_follow_up(o.conn, o.id, snoozed["id"])
        await actions.snooze(
            o.conn,
            o.id,
            row["id"],
            actor_user_id=o.actor,
            expected_updated_at=None,
            preset="next_week",
        )
        skipped = next(c)
        await o.send(skipped, o.sent_for_due(today), "Nyhetsbrev")
        row = await _open_follow_up(o.conn, o.id, skipped["id"])
        await actions.skip(
            o.conn,
            o.id,
            row["id"],
            actor_user_id=o.actor,
            expected_updated_at=None,
            mode="end_sequence",
            reason="Har redan en leverantör",
        )

    # A reply closes the sequence. Then a colleague at the same company answers again,
    # after an outreach to another contact there: company scope closes that one too.
    pool = list(c)
    replied = pair[0] if pair else pool.pop(0)
    await o.send(replied, o.sent_for_due(today), "Sponsring")
    with clock.freeze(o.at(o.cal.subtract_working_days(today, 1), 14)):
        await engine.record_reply(
            o.conn,
            o.id,
            contact_id=replied["id"],
            occurred_at=clock.now(),
            actor_user_id=o.actor,
        )
    if pair is not None:
        # After the first reply, or that reply would answer this outreach too.
        await o.send(pair[1], o.at(o.cal.subtract_working_days(today, 1), 15), "Sponsring")
        with clock.freeze(o.at(today, 9)):
            await engine.record_reply(
                o.conn,
                o.id,
                contact_id=replied["id"],
                occurred_at=clock.now(),
                actor_user_id=o.actor,
            )

    # A manual reminder on a deal, for no contact; a manual outreach entered and voided.
    deal = await _one(
        o.conn,
        "select d.id from deals d join pipeline_stages s on s.id = d.stage_id"
        " where d.organization_id = %s and d.deleted_at is null and s.category = 'open'"
        " order by d.primary_contact_id is not null, d.id limit 1",
        (o.id,),
    )
    with clock.freeze(o.at(today, 13)):
        if deal is not None:
            await actions.create_manual(
                o.conn,
                o.id,
                actor_user_id=o.actor,
                contact_id=None,
                deal_id=deal["id"],
                due_date=o.cal.add_working_days(today, 1),
                note="Ring om avtalet",
            )
        voided = pool[0]
        event = await o.send(voided, o.at(today, 9), "Felregistrerad")
        await engine.void_outreach_event(
            o.conn, o.id, event, o.actor, "Fel kontakt, mejlet gick till en annan"
        )

    await _tasks(o)
    await _notifications(o)
    await _lead_sources(o)
    await _former_member(o)
    await _sponsorship_goal(o)


async def _tasks(o: _Org) -> None:
    """A task due today, one overdue, and one linked to a company in the Papperskorg."""
    deleted = await _one(
        o.conn,
        "select id from companies where organization_id = %s and deleted_at is not null"
        " order by id limit 1",
        (o.id,),
    )
    plans = [
        ("fup-today", "Ring tillbaka om offerten", o.today, o.contacts[0]["company_id"]),
        (
            "fup-overdue",
            "Skicka referenscase",
            o.cal.subtract_working_days(o.today, 3),
            o.contacts[1]["company_id"],
        ),
    ]
    if deleted is not None:
        plans.append(("fup-deleted", "Arkivera gamla avtal", o.today, deleted["id"]))
    for key, title, due, company in plans:
        task_id = o.ctx.stable_id("task", f"{o.key}:{key}")
        row = await _one(
            o.conn,
            "insert into tasks (id, organization_id, title, due_date, status, assignee_user_id,"
            " created_by_user_id, updated_by_user_id)"
            " values (%s, %s, %s, %s, 'todo', %s, %s, %s) on conflict (id) do nothing"
            " returning id",
            (task_id, o.id, title, due, o.actor, o.actor, o.actor),
        )
        if row is not None:
            await o.conn.execute(
                b"insert into task_links (organization_id, task_id, company_id)"
                b" values (%s, %s, %s)",
                (o.id, task_id, company),
            )


async def _notifications(o: _Org) -> None:
    """One read and one unread notification for the acting member."""
    for key, read in (("unread", False), ("read", True)):
        with clock.freeze(o.at(o.today, 8)):
            created = await notify(
                o.conn,
                o.id,
                NewNotification(
                    recipient_user_id=o.actor,
                    type="task_due",
                    link_path="/tasks",
                    params={"count": 2 if read else 1},
                    dedupe_key=f"seed:fup:{key}",
                ),
            )
        if created is not None and read:
            await o.conn.execute(
                b"update notifications set read_at = %s where organization_id = %s and id = %s",
                (o.at(o.today, 9), o.id, created),
            )


async def _lead_sources(o: _Org) -> None:
    """Every lead source of the organization on at least one company (Per källa)."""
    sources = await _all(
        o.conn,
        "select value from field_options where organization_id = %s"
        " and object_type = 'company' and field_key = 'lead_source' and is_active"
        " order by position, value",
        (o.id,),
    )
    for source in sources:
        missing = await _one(
            o.conn,
            "select 1 from companies where organization_id = %s and lead_source = %s"
            " and deleted_at is null",
            (o.id, source["value"]),
        )
        if missing is not None:
            continue
        await o.conn.execute(
            b"update companies set lead_source = %s where id = ("
            b" select id from companies where organization_id = %s and deleted_at is null"
            b" and lead_source is null order by id limit 1)",
            (source["value"], o.id),
        )


async def _former_member(o: _Org) -> None:
    """A deactivated member still owns an open follow-up and a task ("Utan aktiv
    ansvarig" in the queue; handover, #31)."""
    former = await _one(
        o.conn,
        "select user_id from memberships where organization_id = %s and status = 'deactivated'"
        " order by user_id limit 1",
        (o.id,),
    )
    if former is None:
        return
    await o.conn.execute(
        b"update follow_ups set owner_user_id = %s where id = ("
        b" select id from follow_ups where organization_id = %s and status = 'open'"
        b" and kind = 'no_reply' and deleted_at is null order by due_date desc, id limit 1)",
        (former["user_id"], o.id),
    )
    await o.conn.execute(
        b"update tasks set assignee_user_id = %s where organization_id = %s and id = %s",
        (former["user_id"], o.id, o.ctx.stable_id("task", f"{o.key}:fup-overdue")),
    )


GOAL_PERCENT = 60


async def _sponsorship_goal(o: _Org) -> None:
    """A season goal for the sponsorship pipeline, about 60 % secured (#99). The target
    follows from what the widget counts as secured, so the bar shows ~60 % whatever the
    seeded contributions add up to. A won sponsor deal is made first if the season has
    none."""
    pipeline = await _one(
        o.conn,
        "select id, currency from pipelines where organization_id = %s and kind = 'sponsorship'"
        " and deleted_at is null order by position, id limit 1",
        (o.id,),
    )
    if pipeline is None:
        return
    start, end = date(o.today.year - 1, 7, 1), date(o.today.year, 6, 30)
    goal = await _one(
        o.conn,
        "insert into org_goals (organization_id, name, pipeline_id, period_start, period_end,"
        " target_amount_minor, currency, include_in_kind, show_on_dashboard,"
        " created_by_user_id, updated_by_user_id)"
        " values (%s, 'Sponsorintäkter säsongen', %s, %s, %s, 1, %s, true, true, %s, %s)"
        " returning *",
        (o.id, pipeline["id"], start, end, pipeline["currency"], o.actor, o.actor),
    )
    if goal is None:
        raise SeedError("the goal insert returned no row")
    secured = await _secured(o, goal)
    if secured == 0:
        await o.conn.execute(
            b"update deals set stage_id = s.id, closed_at = %s from pipeline_stages s"
            b" where deals.id = (select d.id from deals d join pipeline_stages ds"
            b"  on ds.id = d.stage_id where d.organization_id = %s and d.pipeline_id = %s"
            b"  and d.deleted_at is null and ds.category = 'open'"
            b"  and exists (select 1 from deal_contributions c where c.deal_id = d.id"
            b"   and c.deleted_at is null) order by d.id limit 1)"
            b" and s.id = (select id from pipeline_stages where pipeline_id = %s"
            b"  and category = 'won' and deleted_at is null order by position limit 1)",
            (o.at(o.today, 10), o.id, pipeline["id"], pipeline["id"]),
        )
        secured = await _secured(o, goal)
    if secured == 0:
        return
    # A round target (whole hundreds of kronor) that keeps the bar at about 60 %.
    target = -(-secured * 100 // GOAL_PERCENT // 10_000) * 10_000
    await o.conn.execute(
        b"update org_goals set target_amount_minor = %s where organization_id = %s and id = %s",
        (target, o.id, goal["id"]),
    )


async def _secured(o: _Org, goal: dict) -> int:
    ctx = SimpleNamespace(org=SimpleNamespace(id=o.id))
    progress = await goals._progress(
        o.conn, ctx, {**goal, "pipeline_name": None}, o.today, o.zone
    )
    return progress.secured_minor


async def _large(o: _Org) -> None:
    """Volume for the performance checks: open manual follow-ups and deals."""
    await o.conn.execute(
        b"""
        insert into follow_ups (organization_id, contact_id, company_id, owner_user_id, kind,
                                due_date, original_due_date, created_by_user_id,
                                updated_by_user_id)
        select %(org)s, p.id, p.company_id, %(actor)s, 'manual', d, d, %(actor)s, %(actor)s
          from (select id, company_id, row_number() over (order by id) as n from people
                 where organization_id = %(org)s and deleted_at is null) p
          cross join lateral (select %(today)s::date + (p.n %% 40)::int - 20 as d) due
         where p.n <= %(count)s
        """,
        {"org": o.id, "actor": o.actor, "today": o.today, "count": LARGE_FOLLOW_UPS},
    )
    await o.conn.execute(
        """
        insert into deals (organization_id, name, pipeline_id, stage_id, amount_minor,
                           currency, position, owner_user_id, closed_at)
        select %(org)s, 'Volymaffär ' || n, s.pipeline_id, s.id, 1000000 + n * 1000,
               p.currency, 'v' || lpad(n::text, 5, '0'), %(actor)s,
               case when s.category <> 'open' then %(closed)s::timestamptz end
          from generate_series(1, %(count)s) n
          join lateral (select s.id, s.pipeline_id, s.category from pipeline_stages s
                          join pipelines pl on pl.id = s.pipeline_id
                         where s.organization_id = %(org)s and s.deleted_at is null
                           and pl.is_default
                         order by s.position offset (n %% 5) limit 1) s on true
          join pipelines p on p.id = s.pipeline_id
        """.encode(),
        {
            "org": o.id,
            "actor": o.actor,
            "count": LARGE_DEALS,
            "closed": o.at(o.today, 9),
        },
    )


async def run(ctx: SeedContext) -> None:
    for key, org_id in sorted(ctx.ids["organization"].items()):
        await ctx.set_org(org_id)
        done = await _one(
            ctx.conn,
            "select 1 from outreach_events where organization_id = %s and subject like %s",
            (org_id, MARK + "%"),
        )
        if done is not None:
            continue
        o = _Org(ctx, key, org_id)
        if not await o.load():
            continue
        with clock.freeze(o.at(o.today)):
            await _scenarios(o)
        if ctx.size.name == "large":
            await _large(o)


SEEDER = Seeder("follow_ups", ("email_activity", "tasks", "sponsorship", "trash"), run)
