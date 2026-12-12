"""One-off backfill of quotes for deals already in "Offert skickad" (#119).

`crm quotes-backfill --org <id or slug> [--dry-run]`: every live deal in the
organization's sent-quote stage (the `quotes.sent_stage_id` setting, else every
pipeline's `quote_sent` or `proposal_sent` stage) that has no quote at all (Papperskorg
included, so a deleted backfilled quote is not created again) gets one quote:

- status `sent`, the default title (`default_title`), amount, currency and period from
  the deal, the deal's contact and owner;
- `sent_at` = when the deal last entered the stage according to its field history, else
  its `stage_changed_at`, else its `updated_at`;
- written by the system actor with the history source `migration` ("Migrering").

A second run creates nothing. A deal without a company is skipped and reported (a quote
needs a customer). The dry run reports what it would create and writes nothing.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from crm.audit.service import log_audit_as
from crm.core.db import Database
from crm.kunder.field_templates import SystemContext
from crm.kunder.quotes import QUOTE_SENT_STAGE_KEYS, create_quote, quote_settings
from crm.tenant.tx import Connection, system_tx


@dataclass
class BackfillResult:
    # (deal id, deal name, sent_at, quote number or None in a dry run)
    created: list[tuple[UUID, str, datetime, str | None]] = field(default_factory=list)
    # (deal id, deal name, reason)
    skipped: list[tuple[UUID, str, str]] = field(default_factory=list)


async def _stage_ids(conn: Connection, org_id: UUID) -> list[UUID]:
    settings = await quote_settings(conn, org_id)
    if settings.sent_stage_id is not None:
        cur = await conn.execute(
            "select id from pipeline_stages where organization_id = %s and id = %s"
            " and deleted_at is null",
            (org_id, settings.sent_stage_id),
        )
    else:
        cur = await conn.execute(
            "select s.id from pipeline_stages s join pipelines p"
            " on p.id = s.pipeline_id and p.organization_id = s.organization_id"
            " where s.organization_id = %s and s.key = any(%s) and s.deleted_at is null"
            " and p.deleted_at is null",
            (org_id, list(QUOTE_SENT_STAGE_KEYS)),
        )
    return [row["id"] for row in await cur.fetchall()]


async def _entered_stage_at(conn: Connection, org_id: UUID, deal: dict[str, Any]) -> datetime:
    cur = await conn.execute(
        "select max(occurred_at) as at from record_events"
        " where organization_id = %s and entity_type = 'deal' and entity_id = %s"
        " and ((action = 'updated' and field = 'stage_id' and new_value = to_jsonb(%s::text))"
        " or (action = 'created' and new_value ->> 'stage_id' = %s::text))",
        (org_id, deal["id"], str(deal["stage_id"]), str(deal["stage_id"])),
    )
    row = await cur.fetchone()
    found = row["at"] if row else None
    return found or deal["stage_changed_at"] or deal["updated_at"]


async def backfill_quotes(db: Database, org_id: UUID, *, dry_run: bool) -> BackfillResult:
    result = BackfillResult()
    async with system_tx(db, org_id, source="migration") as conn:
        stages = await _stage_ids(conn, org_id)
        cur = await conn.execute(
            "select d.* from deals d where d.organization_id = %s and d.deleted_at is null"
            " and d.stage_id = any(%s) and not exists (select 1 from quotes q"
            " where q.organization_id = d.organization_id and q.deal_id = d.id)"
            " order by d.created_at, d.id for update of d",
            (org_id, stages),
        )
        deals = [dict(row) for row in await cur.fetchall()]
        ctx = SystemContext.for_org(org_id)
        settings = await quote_settings(conn, org_id)
        for deal in deals:
            if deal["company_id"] is None:
                result.skipped.append((deal["id"], deal["name"], "no_company"))
                continue
            sent_at = await _entered_stage_at(conn, org_id, deal)
            number = None
            if not dry_run:
                valid_until = sent_at.date() + timedelta(days=settings.default_validity_days)
                quote = await create_quote(
                    conn,
                    ctx,  # type: ignore[arg-type]
                    {"deal_id": deal["id"], "valid_until": valid_until},
                    status="sent",
                    sent_at=sent_at,
                    trusted={"owner_user_id": deal["owner_user_id"]},
                    allow_lost_deal=True,
                )
                number = quote["quote_number"]
            result.created.append((deal["id"], deal["name"], sent_at, number))
        if not dry_run and result.created:
            await log_audit_as(
                conn,
                organization_id=org_id,
                actor_user_id=None,
                actor_type="system",
                request_id=None,
                action="quotes.backfilled",
                metadata={"created": len(result.created), "skipped": len(result.skipped)},
            )
    return result
