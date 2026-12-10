"""`crm gdpr-replay-erasures`: erase again after a restore from backup (#116).

A database restored from a dump taken before an erasure holds the erased person again and
knows nothing about the erasure. The journal (crm.gdpr.journal) does. For every entry at
or after `since`, in that entry's organization:

- the contact with the journal's id is erased again, if the restore brought it back;
- so is any other contact that has an address whose keyed hash is in the entry (the same
  person, imported or created twice);
- the suppressions are inserted again (not for an entry without suppressions, #138: an
  unconfirmed newsletter signup purge is replayed as one).

An organization purged after offboarding (#118, an `org_purge` line) that the restore
brought back is purged again first: it goes straight to `offboarding` past its date and
`crm.tenant.offboarding.purge_org` deletes it, with a new tombstone. Its erasure entries
then find no organization.

Idempotent: a second run finds no contact and no missing suppression and changes nothing.
Each replayed erasure writes the audit entry `gdpr.erasure_replayed` with its counts. The
journal is only read, never appended to: these erasures are already in it.
"""

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from uuid import UUID

from crm.core.config import Settings
from crm.core.db import Database
from crm.gdpr import journal, suppression
from crm.gdpr.email_hash import email_hash
from crm.gdpr.erasure import UNCONFIRMED_SIGNUP_PURGE, ContactNotFound, erase
from crm.tenant.tx import Connection, system_tx

REPLAY_REASON = "subject_request"


@dataclass
class ReplayReport:
    entries: int = 0
    contacts_erased: int = 0
    suppressions_added: int = 0
    organizations_missing: int = 0
    organizations_purged: int = 0
    damaged_lines: int = 0
    counts: dict[str, int] = field(default_factory=dict)

    def add_counts(self, counts: dict[str, int]) -> None:
        for key, value in counts.items():
            self.counts[key] = self.counts.get(key, 0) + value


async def _contacts_with_hash(
    conn: Connection, settings: Settings, org_id: UUID, wanted: frozenset[str]
) -> list[UUID]:
    """Contacts of the organization with an address whose hash is in `wanted`."""
    if not wanted:
        return []
    cur = await conn.execute(
        "select person_id, email from person_emails where organization_id = %s", (org_id,)
    )
    found: dict[UUID, None] = {}
    for row in await cur.fetchall():
        try:
            value = email_hash(settings, org_id, row["email"])
        except ValueError:
            continue
        if value in wanted:
            found[row["person_id"]] = None
    return list(found)


async def replay_entry(
    db: Database, settings: Settings, entry: journal.JournalEntry, report: ReplayReport
) -> None:
    hashes = frozenset(entry.email_hashes)
    async with system_tx(db, entry.org_id) as conn:
        cur = await conn.execute("select 1 from organizations where id = %s", (entry.org_id,))
        if await cur.fetchone() is None:
            report.organizations_missing += 1
            return
        cur = await conn.execute(
            "select email_hash from gdpr_suppressions where organization_id = %s"
            " and email_hash = any(%s)",
            (entry.org_id, list(hashes)),
        )
        missing = hashes - {row["email_hash"] for row in await cur.fetchall()}
        candidates = [
            entry.contact_id,
            *await _contacts_with_hash(conn, settings, entry.org_id, hashes),
        ]
    # One transaction per contact: the database allows one erasure per transaction.
    for index, contact_id in enumerate(dict.fromkeys(candidates)):
        async with system_tx(db, entry.org_id) as conn:
            try:
                result = await erase(
                    conn,
                    settings,
                    entry.org_id,
                    contact_id,
                    reason=REPLAY_REASON if entry.suppress else UNCONFIRMED_SIGNUP_PURGE,
                    note=None,
                    actor_user_id=None,
                    # The journal's own id for the journal's contact; others get new ids.
                    erasure_id=entry.erasure_id if index == 0 else _derived_id(entry, contact_id),
                    extra_hashes=entry.email_hashes,
                )
            except ContactNotFound:
                continue
            report.contacts_erased += 1
            report.add_counts(result.counts)
    if not entry.suppress:
        return
    # For an entry whose contact was not restored, the suppressions still are.
    async with system_tx(db, entry.org_id) as conn:
        await suppression.add_suppressions(
            conn, entry.org_id, entry.email_hashes, reason=REPLAY_REASON, created_by=None
        )
    report.suppressions_added += len(missing)


async def replay_org_purge(db: Database, settings: Settings, entry: journal.OrgPurgeEntry) -> bool:
    """Purge again an offboarded organization that a restore brought back (#118)."""
    from crm.core import clock
    from crm.tenant.offboarding import purge_org

    async with system_tx(db, entry.org_id) as conn:
        cur = await conn.execute(
            "update organizations set status = 'offboarding',"
            " offboarding_started_at = coalesce(offboarding_started_at, %s),"
            " offboarding_scheduled_at = %s where id = %s returning id",
            (clock.now(), clock.now(), entry.org_id),
        )
        if await cur.fetchone() is None:
            return False
    await purge_org(db, settings, entry.org_id)
    return True


def _derived_id(entry: journal.JournalEntry, contact_id: UUID) -> UUID:
    from uuid import uuid5

    return uuid5(entry.erasure_id, str(contact_id))


async def replay(
    db: Database, settings: Settings, since: datetime, directory: Path | None = None
) -> ReplayReport:
    """Replay every journal entry at or after `since` (timezone-aware)."""
    if since.tzinfo is None:
        raise ValueError("since must be timezone-aware")
    directory = directory or settings.gdpr_journal_dir
    report = ReplayReport(damaged_lines=journal.damaged_lines(directory))
    for purge in journal.read_org_purges(directory, since):
        if await replay_org_purge(db, settings, purge):
            report.organizations_purged += 1
    for entry in journal.read(directory, since):
        report.entries += 1
        await replay_entry(db, settings, entry, report)
    return report
