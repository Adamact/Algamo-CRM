"""Offboarding an organization (#118): grace period, verified deletion, certificate.

The operator only, from the CLI (`crm org-offboard`, `crm org-cancel-offboarding`,
`crm org-deletion-certificate`); no organization role can start it.

1. **Start** (`start`): needs an organization export (#64, audit `export.backup`) from
   the last 30 days, or a waiver. Every membership ends through the member-offboarding path
   (mailbox links removed and credentials shredded by #70's hook, sessions of people with
   no organization left revoked), pending invitations are revoked, and the organization
   becomes `offboarding` with `offboarding_scheduled_at` 30 days ahead. Until then it is
   read-only: `get_org_context` answers every mutating request with 409 `org_offboarding`.
2. **Cancel** (`cancel`): back to `active`; the memberships the offboarding ended return.
3. **Purge** (`purge_org`, the daily `org_purge` job): past the date, the journal gets an
   `org_purge` line first (so a restore does not bring the organization back, #116), then
   every organization-scoped table is emptied in batches of 1,000 through
   `crm_purge_org_batch` (referencing tables before the tables they reference, history and
   audit last), and `crm_purge_org_finish` verifies that no table holds a row of the
   organization before deleting the organization itself. Interrupted, the next run carries
   on where this one stopped.

What remains is the tombstone in `org_offboarding_log` (ids, a hash of the name, dates,
the operator's label, row counts per table; no personal data) and a platform audit row
`org.purged`. The certificate ("Intyg om radering") is rendered from it.
"""

import hashlib
import html
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from psycopg.types.json import Jsonb

from crm.audit.service import log_audit_as
from crm.core import clock
from crm.core.config import Settings
from crm.core.db import Database
from crm.gdpr import journal
from crm.tenant import members
from crm.tenant.tx import Connection, system_tx

EXPORT_WINDOW = timedelta(days=30)
GRACE_PERIOD = timedelta(days=30)
BATCH_SIZE = 1000
STATEMENT_TIMEOUT = "60s"
EXPORT_ACTION = "export.backup"
# Emptied last: deleting other rows may still write history (a SET NULL foreign key
# updates the referencing row), and the audit log is the last to go.
LAST_TABLES = ("record_events", "audit_log")
STOCKHOLM = ZoneInfo("Europe/Stockholm")


class OffboardingError(Exception):
    """Refused; the message is for the operator."""


def name_hash(name: str) -> str:
    return hashlib.sha256(name.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Started:
    org_id: UUID
    scheduled_at: datetime
    memberships_ended: int
    invitations_revoked: int
    export_at: datetime | None


async def _org_for_update(conn: Connection, org_id: UUID) -> dict[str, Any]:
    cur = await conn.execute(
        "select id, name, status, offboarding_started_at, offboarding_scheduled_at"
        " from organizations where id = %s for update",
        (org_id,),
    )
    row = await cur.fetchone()
    if row is None:
        raise OffboardingError("No organization with that id.")
    return row


async def latest_export(conn: Connection, org_id: UUID) -> datetime | None:
    """The last successful full organization export (#64)."""
    cur = await conn.execute(
        "select max(occurred_at) as at from audit_log where organization_id = %s"
        " and action = %s and outcome = 'success'",
        (org_id, EXPORT_ACTION),
    )
    row = await cur.fetchone()
    return row["at"] if row else None


async def start(db: Database, org_id: UUID, *, operator: str, waiver: str | None) -> Started:
    waiver = (waiver or "").strip() or None
    now = clock.now()
    async with system_tx(db, org_id) as conn:
        org = await _org_for_update(conn, org_id)
        if org["status"] == "offboarding":
            raise OffboardingError(
                f"Already offboarding; the purge is scheduled for "
                f"{org['offboarding_scheduled_at'].isoformat()}."
            )
        export_at = await latest_export(conn, org_id)
        if (export_at is None or now - export_at > EXPORT_WINDOW) and waiver is None:
            raise OffboardingError(
                "No organization export in the last 30 days. Export it first (Inställningar"
                " → Exportera all data) or give --waiver with the reason."
            )
        if export_at is not None and now - export_at > EXPORT_WINDOW:
            export_at = None
        scheduled_at = now + GRACE_PERIOD
        await conn.execute(
            "update organizations set status = 'offboarding', offboarding_started_at = %s,"
            " offboarding_scheduled_at = %s, updated_by_user_id = null where id = %s",
            (now, scheduled_at, org_id),
        )
        ended = await members.deactivate_for_offboarding(conn, org_id)
        cur = await conn.execute(
            "update invitations set revoked_at = %s where organization_id = %s"
            " and accepted_at is null and revoked_at is null and deleted_at is null",
            (now, org_id),
        )
        revoked = cur.rowcount
        await conn.execute(
            "insert into org_offboarding_log (purged_org_id, org_name_sha256, started_at,"
            " scheduled_at, operator, export_at, waiver) values (%s, %s, %s, %s, %s, %s, %s)",
            (org_id, name_hash(org["name"]), now, scheduled_at, operator[:100], export_at,
             waiver is not None),
        )  # fmt: skip
        await log_audit_as(
            conn,
            organization_id=org_id,
            actor_user_id=None,
            actor_type="system",
            request_id=None,
            action="org.offboarding_started",
            target=("organization", org_id),
            metadata={
                "scheduled_at": scheduled_at.isoformat(),
                "export_at": export_at.isoformat() if export_at else None,
                "waiver": waiver,
                "memberships_ended": ended,
                "invitations_revoked": revoked,
            },
        )
    return Started(org_id, scheduled_at, ended, revoked, export_at)


async def cancel(db: Database, org_id: UUID) -> int:
    """Back to normal; returns how many memberships came back."""
    now = clock.now()
    async with system_tx(db, org_id) as conn:
        org = await _org_for_update(conn, org_id)
        if org["status"] != "offboarding":
            raise OffboardingError("The organization is not offboarding.")
        restored = await members.restore_after_offboarding(
            conn, org_id, org["offboarding_started_at"]
        )
        await conn.execute(
            "update organizations set status = 'active', offboarding_started_at = null,"
            " offboarding_scheduled_at = null, updated_by_user_id = null where id = %s",
            (org_id,),
        )
        await conn.execute(
            "update org_offboarding_log set cancelled_at = %s where purged_org_id = %s"
            " and cancelled_at is null and purged_at is null",
            (now, org_id),
        )
        await log_audit_as(
            conn,
            organization_id=org_id,
            actor_user_id=None,
            actor_type="system",
            request_id=None,
            action="org.offboarding_cancelled",
            target=("organization", org_id),
            metadata={"memberships_restored": restored},
        )
    return restored


# --- the purge ------------------------------------------------------------------------------


def purge_order(edges: list[tuple[str, str | None]]) -> list[str]:
    """Tables in deletion order: each table before every table it references (blocking
    foreign keys only), LAST_TABLES at the end. Raises on a cycle."""
    tables = sorted({table for table, _ in edges})
    refs: dict[str, set[str]] = {t: set() for t in tables}
    for table, parent in edges:
        if parent is not None:
            refs[table].add(parent)
    referenced_by: dict[str, set[str]] = {t: set() for t in tables}
    for table, parents in refs.items():
        for parent in parents:
            referenced_by[parent].add(table)
    order: list[str] = []
    ready = sorted(t for t in tables if not referenced_by[t])
    while ready:
        table = ready.pop(0)
        order.append(table)
        for parent in sorted(refs[table]):
            referenced_by[parent].discard(table)
            if not referenced_by[parent] and parent not in order and parent not in ready:
                ready.append(parent)
        ready.sort()
    if len(order) != len(tables):
        stuck = sorted(set(tables) - set(order))
        raise OffboardingError(f"Foreign keys form a cycle: {', '.join(stuck)}")
    return [t for t in order if t not in LAST_TABLES] + [t for t in LAST_TABLES if t in order]


async def _plan(db: Database) -> list[str]:
    async with db.transaction() as conn:
        cur = await conn.execute("select table_name, depends_on from crm_org_purge_plan()")
        edges = [(row["table_name"], row["depends_on"]) for row in await cur.fetchall()]
    return purge_order(edges)


async def _log_row(conn: Connection, org_id: UUID) -> dict[str, Any] | None:
    cur = await conn.execute(
        "select * from org_offboarding_log where purged_org_id = %s and cancelled_at is null"
        " order by started_at desc limit 1",
        (org_id,),
    )
    return await cur.fetchone()


async def purge_org(db: Database, settings: Settings, org_id: UUID) -> dict[str, int]:
    """Empty and delete one organization that is offboarding past its date."""
    async with db.transaction() as conn:
        log = await _log_row(conn, org_id)
        if log is None:
            # Restored from a backup older than the log row (a replay): start one.
            await conn.execute(
                "insert into org_offboarding_log (purged_org_id, org_name_sha256, started_at,"
                " scheduled_at, operator, waiver) values (%s, %s, %s, %s, 'replay', true)",
                (org_id, "0" * 64, clock.now(), clock.now()),
            )
            log = await _log_row(conn, org_id)
        assert log is not None  # noqa: S101 - just inserted
        if log["journaled_at"] is None:
            # Before any row goes, like an erasure (#116): if the purge then fails, the
            # journal still says what the operator asked for.
            journal.append(settings.gdpr_journal_dir, journal.OrgPurgeEntry(org_id, clock.now()))
            await conn.execute(
                "update org_offboarding_log set journaled_at = %s where id = %s",
                (clock.now(), log["id"]),
            )
    counts: dict[str, int] = dict(log["counts"] or {})
    for table in await _plan(db):
        while True:
            async with db.transaction() as conn:
                await conn.execute(f"set local statement_timeout = '{STATEMENT_TIMEOUT}'")
                cur = await conn.execute(
                    "select crm_purge_org_batch(%s, %s::regclass, %s) as n",
                    (org_id, table, BATCH_SIZE),
                )
                row = await cur.fetchone()
                deleted = int(row["n"]) if row else 0
                if deleted:
                    counts[table] = counts.get(table, 0) + deleted
                    await conn.execute(
                        "update org_offboarding_log set counts = %s where id = %s",
                        (Jsonb(counts), log["id"]),
                    )
            if deleted < BATCH_SIZE:
                break
    async with db.transaction() as conn:
        await conn.execute("select crm_purge_org_finish(%s)", (org_id,))
        await conn.execute(
            "update org_offboarding_log set purged_at = %s, counts = %s where id = %s",
            (clock.now(), Jsonb(counts), log["id"]),
        )
        await conn.execute(
            "select crm_insert_platform_audit(null, 'system', 'org.purged', null, null, null,"
            " 'success', null, %s, null, null)",
            (Jsonb({"purged_org_id": str(org_id), "rows": sum(counts.values())}),),
        )
    return counts


async def run_purge(db: Database, settings: Settings) -> dict[str, int]:
    async with db.transaction() as conn:
        cur = await conn.execute("select * from crm_org_purge_due(%s) as id", (clock.now(),))
        due = [row["id"] for row in await cur.fetchall()]
    rows = 0
    for org_id in due:
        rows += sum((await purge_org(db, settings, org_id)).values())
    return {"organizations": len(due), "rows": rows}


# --- the certificate --------------------------------------------------------------------------

TEMPLATE = Path(__file__).resolve().parent / "deletion_certificate.html"


async def certificate_row(db: Database, org_id: UUID) -> dict[str, Any]:
    async with db.transaction() as conn:
        cur = await conn.execute(
            "select * from org_offboarding_log where purged_org_id = %s and purged_at is not null"
            " order by purged_at desc limit 1",
            (org_id,),
        )
        row = await cur.fetchone()
    if row is None:
        raise OffboardingError("The organization has not been purged (no tombstone).")
    return row


def _date(value: datetime | None) -> str:
    return value.astimezone(STOCKHOLM).strftime("%Y-%m-%d %H:%M") if value else "\u2013"


def certificate_html(row: dict[str, Any]) -> str:
    """ "Intyg om radering" in Swedish, from the tombstone only."""
    counts = row["counts"] or {}
    lines = "\n".join(
        f"        <tr><td>{html.escape(table)}</td><td>{count}</td></tr>"
        for table, count in sorted(counts.items())
    )
    values = {
        "org_id": str(row["purged_org_id"]),
        "name_hash": row["org_name_sha256"],
        "started": _date(row["started_at"]),
        "scheduled": _date(row["scheduled_at"]),
        "purged": _date(row["purged_at"]),
        "export": _date(row["export_at"]) if row["export_at"] else "Ingen (undantag)",
        "total": str(sum(int(v) for v in counts.values())),
        "rows": lines,
        "issued": _date(clock.now()),
    }
    text = TEMPLATE.read_text(encoding="utf-8")
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", html.escape(value) if key != "rows" else value)
    return text
