"""The commit of a planned import (#60): "Starta import" and the worker job's chunks.

    await start(conn, ctx, batch_id, confirm_updates=True)   # planned → committing
    while (await run_chunk(db, org_id, batch_id)).more: ...   # the job, chunk by chunk

`run_chunk` takes the next ≤ 250 rows to import (companies, then contacts, then deals,
across all sources, in source order), in **one** transaction under
`pg_advisory_xact_lock(hashtext('import:' || batch_id))`, and marks each row
`committed`, `failed` or `skipped` in that same transaction, so a crash or a second
worker never applies a row twice. Each row is written in its own savepoint through the
KUN services (validation, field history, domain events), with the history context of its
file row (crm.history.context): actor `import` = the importing user, source `import`,
`source_ref` = the batch id, detail `{file_name, sheet_name, row_number}`.

Per row:

- `create`: matched again first; a strong match that appeared since the plan (a
  colleague created the same email) fails the row with `changed_since_review` and
  creates nothing. Likely duplicates (#42) are not asked again: the plan showed them.
- `update` / `restore_and_update`: the batch's update policy (crm.imports.update_policy)
  decides the fields; only changed ones are written, and kept as `previous_values` /
  `applied_values` for undo (#61). New addresses are added, never replacing the primary.
- Values of the row's in-batch duplicates are merged in ("first non-empty wins").
- Links to companies and contacts of the batch resolve through the `result_record_id`
  of the row with that `group_key`, committed in an earlier chunk.
- `import_note` becomes one note "Importerade uppgifter" on the record.
- A contact row with an address on the GDPR suppression list (#116) is `skipped` with
  `error_code = 'email_suppressed'` and writes nothing (#112): "Raden hoppades över:
  adressen är spärrad efter en radering". Counted as `suppressed` in the result.

No cell value is logged: batch id, chunk and counts only.
"""

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from psycopg.types.json import Jsonb

from crm.audit.service import log_audit, log_audit_as
from crm.auth.deps import CurrentUser
from crm.auth.permissions import permissions_for
from crm.core.config import get_settings
from crm.core.db import Database
from crm.core.errors import ApiError
from crm.dedupe import matcher
from crm.dedupe.match_keys import company_keys, contact_keys
from crm.dedupe.settings import ignored_domains_for
from crm.gdpr.suppression import suppressed_among
from crm.history.context import set_history_context
from crm.imports import repo, staging
from crm.imports.plan_rows import LINK_KEYS
from crm.imports.planner import Options, merged_values
from crm.imports.records import (
    RECORD_TYPE,
    current_record,
    service_field,
    service_values,
    stored_value,
)
from crm.imports.retention import clear_uncommitted_values
from crm.imports.update_policy import EMAIL_FIELDS, field_diff
from crm.kunder import companies, deals, notes, people
from crm.privacy.provenance import PROVENANCE, provenance_of, set_provenance
from crm.tenant.context import Membership, Organization, OrgContext
from crm.tenant.tx import Connection, system_tx

logger = logging.getLogger(__name__)

CHUNK_SIZE = 250
UNDO_DAYS = 30
TO_IMPORT = ("create", "update", "restore_and_update")
SUPPRESSED = "email_suppressed"
NOTE_TITLE = "Importerade uppgifter"


class ImportStopped(Exception):
    """The batch cannot go on (cancelled meanwhile, the importer left the organization)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class ChunkResult:
    more: bool
    committed: int = 0
    failed: int = 0
    skipped: int = 0


STALLED_AFTER = timedelta(minutes=2)


def job_id(batch_id: UUID) -> str:
    """arq refuses a second job with the same id: double clicks enqueue once."""
    return f"import-commit:{batch_id}"


def resume_job_id(batch_id: UUID, now: datetime | None = None) -> str:
    """ "Fortsätt import": a new id, at most one per minute."""
    minute = int((now or datetime.now(UTC)).timestamp() // 60)
    return f"import-commit:{batch_id}:{minute}"


async def stalled(conn: Connection, ctx: OrgContext, batch_id: UUID) -> bool:
    """`committing` without a finished chunk for 2 minutes ("Pausad")."""
    cur = await conn.execute(
        "select 1 from import_batches where organization_id = %s and id = %s"
        " and status = 'committing' and last_activity_at < now() - %s",
        (ctx.org.id, batch_id, STALLED_AFTER),
    )
    return await cur.fetchone() is not None


# --- starting ----------------------------------------------------------------------------


async def start(
    conn: Connection, ctx: OrgContext, batch_id: UUID, *, confirm_updates: bool
) -> dict[str, Any]:
    """`planned` → `committing` (or a `committing` batch again: resume). Rows planned
    `skip` are marked `skipped` here."""
    batch = await repo.batch_row(conn, ctx, batch_id, lock=True)
    # Starting and "Fortsätt import" (#61): the importer or an org admin.
    repo.assert_may_manage(ctx, batch)
    if batch["status"] == "committing":
        return batch
    if batch["status"] != "planned":
        raise ApiError(409, "import_not_committable")
    plan = (batch.get("counts") or {}).get("plan") or {}
    by_action = plan.get("by_action") or {}
    if (by_action.get("update", 0) + by_action.get("restore_and_update", 0)) and not (
        confirm_updates
    ):
        # "Jag förstår att befintliga poster uppdateras".
        raise ApiError(422, "confirm_updates_required")
    await conn.execute(
        "update import_rows set status = 'skipped', updated_at = now()"
        " where organization_id = %s and batch_id = %s and status in ('valid', 'warning')"
        " and (planned_action is null or planned_action not in ('create', 'update',"
        " 'restore_and_update'))",
        (ctx.org.id, batch_id),
    )
    cur = await conn.execute(
        "select count(*) as n from import_rows where organization_id = %s and batch_id = %s"
        " and status in ('valid', 'warning')",
        (ctx.org.id, batch_id),
    )
    total = int((await cur.fetchone() or {"n": 0})["n"])
    await conn.execute(
        "update import_batches set status = 'committing', progress = %s,"
        " last_activity_at = now() where organization_id = %s and id = %s",
        (Jsonb({"commit": {"done": 0, "total": total, "failed": 0}}), ctx.org.id, batch_id),
    )
    await log_audit(
        conn,
        ctx,
        "import.started",
        ("import_batch", batch_id),
        {"batch_id": str(batch_id), "rows": total},
    )
    return await repo.batch_row(conn, ctx, batch_id)


# --- the job's chunks --------------------------------------------------------------------


async def importer_context(
    conn: Connection, db: Database, org_id: UUID, user_id: UUID
) -> OrgContext:
    """The importing user's context in the organization, as for their own request."""
    cur = await conn.execute(
        "select o.id, o.name, o.slug, o.kind, o.default_locale, o.time_zone, o.currency,"
        " o.accent_color, m.id as membership_id, m.role, m.status, m.title, m.last_seen_at,"
        " u.email, u.display_name, u.locale"
        " from organizations o"
        " join memberships m on m.organization_id = o.id and m.user_id = %s"
        " join users u on u.id = m.user_id"
        " where o.id = %s",
        (user_id, org_id),
    )
    row = await cur.fetchone()
    if row is None or row["status"] != "active":
        raise ImportStopped("importer_not_member")
    return OrgContext(
        org=Organization(
            id=row["id"],
            name=row["name"],
            slug=row["slug"],
            kind=row["kind"],
            default_locale=row["default_locale"],
            time_zone=row["time_zone"],
            currency=str(row["currency"]).strip(),
            accent_color=row["accent_color"],
        ),
        membership=Membership(
            id=row["membership_id"],
            role=row["role"],
            status=row["status"],
            title=row["title"],
            last_seen_at=row["last_seen_at"],
        ),
        user=CurrentUser(
            id=user_id,
            email=row["email"],
            display_name=row["display_name"],
            locale=row["locale"],
            session_id=UUID(int=0),
        ),
        request_id=None,
        db=db,
        permissions=permissions_for(row["role"]),
    )


_NEXT_ROWS = """
select r.id, r.source_id, r.source_row_number, r.entity_type, r.group_key, r.values,
       r.issues, r.planned_action, r.match_record_id, s.file_name, s.sheet_name
from import_rows r
join import_sources s on s.organization_id = r.organization_id and s.id = r.source_id
where r.organization_id = %s and r.batch_id = %s and r.status in ('valid', 'warning')
order by case r.entity_type when 'company' then 0 when 'contact' then 1 else 2 end,
         s.position, r.source_row_number, r.id
limit %s
for update of r skip locked
"""


async def run_chunk(db: Database, org_id: UUID, batch_id: UUID) -> ChunkResult:
    """Import the next chunk; `more` is false once the batch is done (or not committing)."""
    async with system_tx(db, org_id, source="import") as conn:
        await conn.execute("select pg_advisory_xact_lock(hashtext(%s))", (f"import:{batch_id}",))
        cur = await conn.execute(
            "select id, status, options, progress, created_by_user_id from import_batches"
            " where organization_id = %s and id = %s for update",
            (org_id, batch_id),
        )
        batch = await cur.fetchone()
        if batch is None or batch["status"] != "committing":
            return ChunkResult(more=False)
        ctx = await importer_context(conn, db, org_id, batch["created_by_user_id"])
        cur = await conn.execute(_NEXT_ROWS, (org_id, batch_id, CHUNK_SIZE))
        rows = [dict(r) for r in await cur.fetchall()]
        if not rows:
            await _finish(conn, ctx, batch_id)
            return ChunkResult(more=False)
        writer = _Writer(conn, ctx, batch_id, Options.of(batch["options"]))
        await writer.prepare(rows)
        committed = failed = skipped = 0
        for row in rows:
            outcome = await writer.write(row)
            if outcome == "committed":
                committed += 1
            elif outcome == "failed":
                failed += 1
            else:
                skipped += 1
        progress = dict(batch["progress"] or {}).get("commit") or {}
        done = int(progress.get("done", 0)) + len(rows)
        await conn.execute(
            "update import_batches set progress = %s, last_activity_at = now()"
            " where organization_id = %s and id = %s",
            (
                Jsonb(
                    {
                        "commit": {
                            **progress,
                            "done": done,
                            "failed": int(progress.get("failed", 0)) + failed,
                        }
                    }
                ),
                org_id,
                batch_id,
            ),
        )
    logger.info(
        "import chunk committed",
        extra={
            "batch_id": str(batch_id),
            "rows": len(rows),
            "failed": failed,
            "skipped": skipped,
        },
    )
    return ChunkResult(more=True, committed=committed, failed=failed, skipped=skipped)


async def _finish(conn: Connection, ctx: OrgContext, batch_id: UUID) -> None:
    cur = await conn.execute(
        "select status, entity_type, planned_action, error_code, count(*) as n"
        " from import_rows where organization_id = %s and batch_id = %s group by 1, 2, 3, 4",
        (ctx.org.id, batch_id),
    )
    # `excluded`: rows the member left out in Granska; `not_imported`: rows with errors;
    # `suppressed`: contact rows skipped for an erased person's address (#112).
    counts: dict[str, Any] = {
        "committed": {},
        "failed": 0,
        "skipped": 0,
        "suppressed": 0,
        "excluded": 0,
        "not_imported": 0,
    }
    for row in await cur.fetchall():
        n = int(row["n"])
        if row["status"] == "committed":
            by = counts["committed"].setdefault(row["entity_type"], {})
            by[row["planned_action"]] = by.get(row["planned_action"], 0) + n
        elif row["status"] == "failed":
            counts["failed"] += n
        elif row["status"] == "skipped" and row["error_code"] == SUPPRESSED:
            counts["suppressed"] += n
        elif row["status"] == "skipped":
            counts["skipped"] += n
        elif row["status"] == "excluded":
            counts["excluded"] += n
        else:
            counts["not_imported"] += n
    status = "partially_committed" if counts["failed"] else "committed"
    await conn.execute(
        "update import_batches set status = %s, committed_at = now(),"
        " undo_expires_at = now() + %s, counts = counts || %s, last_activity_at = now()"
        " where organization_id = %s and id = %s",
        (
            status,
            timedelta(days=UNDO_DAYS),
            Jsonb({"result": counts}),
            ctx.org.id,
            batch_id,
        ),
    )
    await clear_uncommitted_values(conn, ctx.org.id, batch_id)
    await log_audit_as(
        conn,
        organization_id=ctx.org.id,
        actor_user_id=ctx.user.id,
        actor_type="import",
        request_id=None,
        action="import.committed",
        target=("import_batch", batch_id),
        metadata={"batch_id": str(batch_id), **counts},
    )


async def fail(db: Database, org_id: UUID, batch_id: UUID, code: str) -> None:
    """The batch stops (`failed`); rows already committed stay."""
    async with system_tx(db, org_id, source="import") as conn:
        cur = await conn.execute(
            "update import_batches set status = 'failed', progress = progress || %s,"
            " last_activity_at = now()"
            " where organization_id = %s and id = %s and status = 'committing'",
            (Jsonb({"error": code}), org_id, batch_id),
        )
        if cur.rowcount:
            await log_audit_as(
                conn,
                organization_id=org_id,
                actor_user_id=None,
                actor_type="system",
                request_id=None,
                action="import.failed",
                target=("import_batch", batch_id),
                metadata={"batch_id": str(batch_id), "code": code},
            )


# --- one row -----------------------------------------------------------------------------


class RowFailed(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _note_doc(text: str) -> dict[str, Any]:
    return {
        "type": "doc",
        "content": [
            {"type": "paragraph", "content": [{"type": "text", "text": line}]}
            if line
            else {"type": "paragraph"}
            for line in text.splitlines()
        ],
    }


# What a link to a batch group resolves to: the record the row created or updated, or,
# for a row skipped on purpose, the live record it matched.
_LINK_TARGETS = """
select r.group_key, r.entity_type, r.status, r.planned_action,
       coalesce(r.result_record_id, c.id, p.id) as record_id
from import_rows r
left join companies c on r.status = 'skipped' and r.entity_type = 'company'
     and c.organization_id = r.organization_id and c.id = r.match_record_id
     and c.deleted_at is null and c.merged_into_id is null
left join people p on r.status = 'skipped' and r.entity_type = 'contact'
     and p.organization_id = r.organization_id and p.id = r.match_record_id
     and p.deleted_at is null and p.merged_into_id is null
where r.organization_id = %s and r.batch_id = %s and r.entity_type in ('company', 'contact')
  and (r.match_reason is distinct from 'in_batch')
  and coalesce(r.result_record_id, c.id, p.id) is not null
"""


def _provenance(row: Mapping[str, Any]) -> tuple[str, str]:
    """The contact's data source (#111): the import, with its file and row."""
    return "import", f"{row['file_name']} (rad {row['source_row_number']})"


class _Writer:
    """Writes the rows of one chunk; one savepoint per row."""

    def __init__(self, conn: Connection, ctx: OrgContext, batch_id: UUID, options: Options) -> None:
        self.conn = conn
        self.ctx = ctx
        self.batch_id = batch_id
        self.options = options
        self.duplicates: dict[UUID, list[dict[str, Any]]] = {}
        self.results: dict[str, UUID] = {}
        self.created: set[UUID] = set()
        self.ignored: frozenset[str] = frozenset()

    async def prepare(self, rows: Sequence[Mapping[str, Any]]) -> None:
        """Duplicates' values of the chunk's rows, and the records the batch made so far."""
        org = self.ctx.org.id
        self.ignored = await ignored_domains_for(self.conn, org)
        cur = await self.conn.execute(
            "select r.match_record_id, r.values from import_rows r"
            " join import_sources s on s.organization_id = r.organization_id"
            " and s.id = r.source_id"
            " where r.organization_id = %s and r.batch_id = %s and r.match_reason = 'in_batch'"
            " and r.match_record_id = any(%s) and r.status not in ('excluded', 'error')"
            " order by s.position, r.source_row_number, r.id",
            (org, self.batch_id, [r["id"] for r in rows]),
        )
        for dup in await cur.fetchall():
            self.duplicates.setdefault(dup["match_record_id"], []).append(dup["values"])
        cur = await self.conn.execute(_LINK_TARGETS, (org, self.batch_id))
        for done in await cur.fetchall():
            self.results[f"{done['entity_type']}:{done['group_key']}"] = done["record_id"]
            if done["status"] == "committed" and done["planned_action"] == "create":
                self.created.add(done["record_id"])

    async def write(self, row: Mapping[str, Any]) -> Literal["committed", "failed", "skipped"]:
        """Import one row; a failed or skipped row is marked with its code."""
        if await self._suppressed(row):
            await self.conn.execute(
                "update import_rows set status = 'skipped', error_code = %s, updated_at = now()"
                " where organization_id = %s and id = %s",
                (SUPPRESSED, self.ctx.org.id, row["id"]),
            )
            return "skipped"
        try:
            async with self.conn.transaction():
                await set_history_context(
                    self.conn,
                    source="import",
                    source_ref=str(self.batch_id),
                    detail={
                        "file_name": row["file_name"],
                        "sheet_name": row["sheet_name"],
                        "row_number": row["source_row_number"],
                    },
                    actor_type="import",
                    user_id=self.ctx.user.id,
                )
                record_id, previous, applied = await self._apply(row)
                await self.conn.execute(
                    "update import_rows set status = 'committed', result_record_id = %s,"
                    " previous_values = %s, applied_values = %s, committed_at = now(),"
                    " updated_at = now() where organization_id = %s and id = %s",
                    (
                        record_id,
                        Jsonb(staging.jsonable(previous)) if previous is not None else None,
                        Jsonb(staging.jsonable(applied)),
                        self.ctx.org.id,
                        row["id"],
                    ),
                )
        except (ApiError, RowFailed) as error:
            await self._failed(row, error.code)
            return "failed"
        except Exception:
            logger.exception(
                "import row failed",
                extra={"batch_id": str(self.batch_id), "row_id": str(row["id"])},
            )
            await self._failed(row, "unexpected")
            return "failed"
        self.results[f"{row['entity_type']}:{row['group_key']}"] = record_id
        if row["planned_action"] == "create":
            self.created.add(record_id)
        return "committed"

    async def _suppressed(self, row: Mapping[str, Any]) -> bool:
        """A contact row with an address of a person this organization erased (#112).
        The whole row is left out: the erasure must not be undone by an old spreadsheet."""
        if row["entity_type"] != "contact":
            return False
        addresses = self._emails(self._incoming(row))
        if not addresses:
            return False
        return bool(await suppressed_among(self.conn, get_settings(), self.ctx.org.id, addresses))

    async def _failed(self, row: Mapping[str, Any], code: str) -> None:
        await self.conn.execute(
            "update import_rows set status = 'failed', error_code = %s, updated_at = now()"
            " where organization_id = %s and id = %s",
            (code[:100], self.ctx.org.id, row["id"]),
        )

    # --- what to write -------------------------------------------------------------------

    def _incoming(self, row: Mapping[str, Any]) -> dict[str, Any]:
        rows = [row["values"], *self.duplicates.get(row["id"], [])]
        return {k: v for k, v in merged_values(rows).items() if k not in LINK_KEYS}

    def _link(self, values: Mapping[str, Any], entity: str) -> UUID | None:
        """The record a link key names: created or updated earlier in the batch, or given."""
        key = f"{entity}_group_key"
        if values.get(key):
            return self.results.get(f"{entity}:{values[key]}")
        literal = values.get(f"{entity}_id")
        return UUID(str(literal)) if literal else None

    def _links(self, row: Mapping[str, Any]) -> dict[str, UUID]:
        values = row["values"]
        found: dict[str, UUID] = {}
        company = self._link(values, "company")
        if company is not None and row["entity_type"] in ("contact", "deal"):
            found["company_id"] = company
        if row["entity_type"] == "deal":
            contact = self._link(values, "contact")
            if contact is not None:
                found["primary_contact_id"] = contact
        return found

    async def _apply(
        self, row: Mapping[str, Any]
    ) -> tuple[UUID, dict[str, Any] | None, dict[str, Any]]:
        incoming = self._incoming(row)
        links = self._links(row)
        if row["planned_action"] == "create":
            record_id, applied = await self._create(row, incoming, links)
            previous = None
        else:
            record_id, previous, applied = await self._update(row, incoming, links)
        if row["entity_type"] == "contact" and row["planned_action"] != "create":
            # Never resets "Kontakta inte" (crm.privacy.provenance). The earlier source is
            # kept for the undo (#61).
            before = await provenance_of(self.conn, self.ctx.org.id, record_id)
            source, detail = _provenance(row)
            changed = await set_provenance(self.conn, self.ctx.org.id, record_id, source, detail)
            if changed and previous is not None:
                previous[PROVENANCE] = before
                applied[PROVENANCE] = {"data_source": source, "data_source_detail": detail}
        note = incoming.get("import_note")
        if note:
            await notes.create_note(
                self.conn,
                self.ctx,
                title=NOTE_TITLE,
                body=_note_doc(str(note)),
                links=[(RECORD_TYPE[row["entity_type"]], record_id)],
            )
            applied["import_note"] = note
        return record_id, previous, applied

    async def _strong_match(self, row: Mapping[str, Any], incoming: Mapping[str, Any]) -> bool:
        """A record outside this batch that the planner would match strongly now."""
        org = self.ctx.org.id
        if row["entity_type"] == "company":
            keys = company_keys(incoming, self.ignored)
            found = await matcher.find_companies(
                self.conn,
                org,
                org_numbers=[keys.org_number] if keys.org_number else [],
                domains=[keys.domain] if keys.domain else [],
                names=[],
                ignored=self.ignored,
            )
            hits = list(found.by_org_number.values()) + [
                c
                for found_list in found.by_domain.values()
                for c in found_list
                if not keys.conflicts_with(c.org_number)
            ]
        elif row["entity_type"] == "contact":
            keys = contact_keys(incoming)
            found_people = await matcher.find_people(
                self.conn,
                org,
                emails=list(keys.emails),
                linkedin=[keys.linkedin] if keys.linkedin else [],
            )
            hits = list(found_people.by_email.values()) + [
                p for found_list in found_people.by_linkedin.values() for p in found_list
            ]
        else:
            return False
        return any(hit.id not in self.created for hit in hits)

    async def _create(
        self, row: Mapping[str, Any], incoming: dict[str, Any], links: Mapping[str, UUID]
    ) -> tuple[UUID, dict[str, Any]]:
        entity = row["entity_type"]
        if await self._strong_match(row, incoming):
            raise RowFailed("changed_since_review")
        standard, custom = service_values(entity, incoming)
        standard.update(links)
        if entity == "company" and not standard.get("lead_source"):
            # "Leadkälla för nya företag" (#274); a mapped Leadkälla column wins.
            lead_source = self.options.new_company_lead_source
            if lead_source:
                standard["lead_source"] = lead_source
        addresses = self._emails(incoming) if entity == "contact" else []
        record = await self._create_record(row, {**standard, "custom_fields": custom}, addresses)
        applied = {**standard, **custom}
        if addresses:
            applied["emails"] = addresses
        return record["id"], applied

    async def _create_record(
        self, row: Mapping[str, Any], data: Mapping[str, Any], addresses: list[str]
    ) -> dict[str, Any]:
        """Create through the service. Likely duplicates (#42) are not asked again: the plan
        showed them as warnings and the user went on. Hard conflicts still refuse."""
        entity = row["entity_type"]
        if entity == "company":
            return await companies.create_company(
                self.conn,
                self.ctx,
                data,
                confirm_personal_number=any(
                    i.get("code") == "org_number_is_personal_id" for i in row["issues"]
                ),
                check_likely_duplicates=False,
            )
        if entity == "contact":
            return await people.create_person(
                self.conn,
                self.ctx,
                data,
                [{"email": address} for address in addresses],
                check_likely_duplicates=False,
                provenance=_provenance(row),
            )
        return await deals.create_deal(self.conn, self.ctx, data)

    @staticmethod
    def _emails(values: Mapping[str, Any]) -> list[str]:
        found: list[str] = []
        for name in EMAIL_FIELDS:
            value = values.get(name)
            for item in value if isinstance(value, list) else [value]:
                if isinstance(item, str) and item.strip():
                    address = item.strip().lower()
                    if address not in found:
                        found.append(address)
        return found

    async def _update(
        self, row: Mapping[str, Any], incoming: dict[str, Any], links: Mapping[str, UUID]
    ) -> tuple[UUID, dict[str, Any], dict[str, Any]]:
        entity = row["entity_type"]
        record_type = RECORD_TYPE[entity]
        record_id = row["match_record_id"]
        if record_id is None:
            raise RowFailed("changed_since_review")
        current = await current_record(self.conn, self.ctx.org.id, record_type, record_id)
        if current is None or current.row.get("merged_into_id") is not None:
            raise RowFailed("changed_since_review")
        if current.deleted:
            if row["planned_action"] != "restore_and_update":
                raise RowFailed("changed_since_review")
            await self._restore(record_type, record_id)
            current = await current_record(self.conn, self.ctx.org.id, record_type, record_id)
            if current is None:
                raise RowFailed("changed_since_review")
        changes = field_diff(
            current.values, incoming, self.options.update_policy, current_emails=current.emails
        )
        edits: list[tuple[str, Any, Any]] = []
        previous: dict[str, Any] = {}
        applied: dict[str, Any] = {}
        for change in changes:
            if change.field in ("emails", "import_note"):
                continue
            target = service_field(entity, change.field)
            if target is None:
                continue
            edits.append((target, stored_value(current, change.field), change.new))
            previous[target] = stored_value(current, change.field)
            applied[target] = change.new
        for column, linked in links.items():
            old = current.row.get(column)
            if old != linked and (old is None or self.options.update_policy == "overwrite"):
                edits.append((column, old, linked))
                previous[column] = old
                applied[column] = linked
        if edits:
            await self._edit(record_type, record_id, edits)
        added = next((c for c in changes if c.field == "emails"), None)
        if added is not None and record_type == "person":
            new = [a for a in added.new if a not in current.emails]
            for address in new:
                await people.add_email(self.conn, self.ctx, record_id, address)
            if new:
                previous["emails"] = list(current.emails)
                applied["emails"] = new
        if row["planned_action"] == "restore_and_update":
            applied["restored"] = True
        return record_id, previous, applied

    async def _restore(self, record_type: str, record_id: UUID) -> None:
        if record_type == "company":
            await companies.restore_company(self.conn, self.ctx, record_id)
        elif record_type == "person":
            await people.restore_person(self.conn, self.ctx, record_id)
        else:
            await deals.restore_deal(self.conn, self.ctx, record_id)

    async def _edit(
        self, record_type: str, record_id: UUID, edits: Sequence[tuple[str, Any, Any]]
    ) -> None:
        if record_type == "company":
            await companies.update_company_fields(
                self.conn, self.ctx, record_id, edits, confirm_personal_number=True
            )
        elif record_type == "person":
            await people.update_person_fields(self.conn, self.ctx, record_id, edits)
        else:
            await deals.update_deal_fields(self.conn, self.ctx, record_id, edits)
