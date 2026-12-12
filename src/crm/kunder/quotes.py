"""Offerter (#119): a quote is its own record on a deal, with amount, tier and validity.

- `create_quote`, `update_quote` (guarded by `expected_updated_at`, 409 `stale_write`),
  `delete_quote` / `restore_quote` (Papperskorg), `list_quotes` (filters, sort, cursor).
- Quote numbers `OFF-{YYYY}-{NNNN}` come from `quote_number_sequences`, per organization
  and calendar year in Europe/Stockholm, allocated in the creating transaction: concurrent
  creates queue on the counter row and a rolled-back create leaves no gap.
- A quote's `status` is not edited here: the status actions (crm.kunder.quote_workflow,
  #121) call `sync_deal_stage_from_quote` when a quote is sent. So must the public API
  (#136) and imports. Which actions a status allows is crm.kunder.quote_status.
- Tiers come from `quote_tiers` (crm.kunder.quote_tiers); a quote on a sponsorship deal
  names its sponsorship package (#49) instead.

Every write goes through the scoped helpers, so the history trigger records it (R4) and
the request's audit row is written by `org_tx`.
"""

import base64
import binascii
import json
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from typing import Any
from uuid import UUID

from psycopg import sql
from pydantic import BaseModel, Field

from crm.core import clock
from crm.core.errors import ApiError
from crm.domain.money import MAX_MINOR, InvalidAmount, parse_swedish_amount
from crm.entities import soft_delete as trash
from crm.entities.ownership import can_own_records
from crm.entities.registry import REGISTRY, EntityType, FieldSpec, Ownable, ParentRef
from crm.kunder import deals as deal_service
from crm.kunder.presenting import audit_fields, user_names
from crm.kunder.quote_status import allowed_actions
from crm.kunder.quote_tiers import BILLING_PERIODS
from crm.kunder.timeline_children import ChildEvent, Description, register_child_timeline_source
from crm.tenant.context import OrgContext
from crm.tenant.scoped import StaleWriteError, fetch_one_scoped, insert_scoped, update_scoped
from crm.tenant.settings import register_settings_section
from crm.tenant.tx import Connection

TABLE = "quotes"
ENTITY = "quote"
STATUSES = ("draft", "sent", "accepted", "rejected", "expired", "withdrawn")
# The stage keys the Kunder templates give "Offert skickad" and, in sponsorship pipelines,
# "Förslag skickat" (crm.kunder.pipeline_templates); a pipeline has at most one of them.
QUOTE_SENT_STAGE_KEYS = ("quote_sent", "proposal_sent")

_F = "fields.quote"


def default_title(deal_name: str) -> str:
    """The default title: the deal's name, an en dash (U+2013) and "offert"."""
    return f"{deal_name} \N{EN DASH} offert"


QUOTE = REGISTRY.register(
    EntityType(
        entity_type=ENTITY,
        table=TABLE,
        label_key="entities.quote",
        display_sql="quote_number || ' ' || title",
        # The Offerter list opens the quote's panel (#120).
        href_template="/o/{org_slug}/quotes?quote={id}",
        fields={
            "deal_id": FieldSpec(f"{_F}.deal", "relation", relation_to="deal"),
            "company_id": FieldSpec(f"{_F}.company", "relation", relation_to="company"),
            "contact_person_id": FieldSpec(
                f"{_F}.contact_person", "relation", relation_to="person"
            ),
            "supersedes_quote_id": FieldSpec(f"{_F}.supersedes", "relation", relation_to="quote"),
            "quote_number": FieldSpec(f"{_F}.quote_number", "text"),
            "title": FieldSpec(f"{_F}.title", "text"),
            "status": FieldSpec(f"{_F}.status", "select", STATUSES),
            "tier_id": FieldSpec(f"{_F}.tier", "relation", relation_to="quote_tier"),
            "sponsorship_package_id": FieldSpec(
                f"{_F}.sponsorship_package", "relation", relation_to="sponsorship_package"
            ),
            "amount_minor": FieldSpec(f"{_F}.amount", "money_minor"),
            "currency": FieldSpec(f"{_F}.currency", "text"),
            "billing_period": FieldSpec(f"{_F}.billing_period", "select", BILLING_PERIODS),
            "value_description": FieldSpec(f"{_F}.value_description", "longtext"),
            "invoice_volume_per_month": FieldSpec(f"{_F}.invoice_volume", "text"),
            "binding_months": FieldSpec(f"{_F}.binding_months", "text"),
            "valid_until": FieldSpec(f"{_F}.valid_until", "date"),
            "sent_at": FieldSpec(f"{_F}.sent_at", "date"),
            "decided_at": FieldSpec(f"{_F}.decided_at", "date"),
            "decision_reason": FieldSpec(f"{_F}.decision_reason", "longtext"),
            "owner_user_id": FieldSpec(f"{_F}.owner", "user"),
            "notes": FieldSpec(f"{_F}.notes", "longtext"),
        },
        ownable=Ownable(),
        parent_refs=(ParentRef("deal_id", "deal"),),
        unique_constraints={"quotes_number_key": ("quote_number",)},
        soft_deletable=True,
        generic_trash=True,
    )
)


# --- settings ------------------------------------------------------------------------------


class QuoteSettings(BaseModel):
    # "Offerten gäller i" (days) for a new quote's valid_until.
    default_validity_days: int = Field(default=30, ge=1, le=365)
    # "Steg för skickad offert": None means each pipeline's own "Offert skickad" (or, in a
    # sponsorship pipeline, "Förslag skickat") stage.
    sent_stage_id: UUID | None = None
    # "Påminn om offert X arbetsdagar före sista giltighetsdag" (#121): a sent quote's
    # reminder falls due this many working days before its `valid_until` (which itself is
    # not counted); 0 reminds on the last valid day.
    expiry_reminder_working_days: int = Field(default=3, ge=0, le=30)


async def _validate_settings(conn: Connection, ctx: OrgContext, values: BaseModel) -> None:
    stage_id = getattr(values, "sent_stage_id", None)
    if stage_id is None:
        return
    cur = await conn.execute(
        "select category from pipeline_stages where organization_id = %s and id = %s"
        " and deleted_at is null",
        (ctx.org.id, stage_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise invalid("sent_stage_id", "not_found")
    if row["category"] != "open":
        # The sync never closes a deal: won and lost stay a human decision.
        raise invalid("sent_stage_id", "closed_stage")


QUOTE_SETTINGS = register_settings_section("quotes", QuoteSettings, validate=_validate_settings)


async def quote_settings(conn: Connection, org_id: UUID) -> QuoteSettings:
    """The organization's quote settings without a permission check (services, jobs)."""
    cur = await conn.execute(
        "select settings -> 'quotes' as value from organizations where id = %s", (org_id,)
    )
    row = await cur.fetchone()
    stored = row["value"] if row and isinstance(row["value"], dict) else {}
    return QuoteSettings.model_validate(stored)


# --- numbers -------------------------------------------------------------------------------


def format_quote_number(year: int, value: int) -> str:
    return f"OFF-{year}-{value:04d}"


async def next_quote_number(conn: Connection, org_id: UUID, year: int | None = None) -> str:
    """The next number of the organization's year (Europe/Stockholm), in the caller's
    transaction. The upsert locks the counter row until commit, so parallel creates wait
    for each other; a rollback undoes the bump."""
    year = year if year is not None else clock.today().year
    cur = await conn.execute(
        "insert into quote_number_sequences (organization_id, year, last_value)"
        " values (%s, %s, 1) on conflict (organization_id, year)"
        " do update set last_value = quote_number_sequences.last_value + 1"
        " returning last_value",
        (org_id, year),
    )
    row = await cur.fetchone()
    if row is None:  # pragma: no cover - upsert ... returning always returns the row
        raise RuntimeError("quote number allocation returned no row")
    return format_quote_number(year, int(row["last_value"]))


# --- validation ----------------------------------------------------------------------------

EDITABLE = (
    "title",
    "contact_person_id",
    "tier_id",
    "sponsorship_package_id",
    "amount_minor",
    "amount",
    "currency",
    "billing_period",
    "value_description",
    "invoice_volume_per_month",
    "binding_months",
    "valid_until",
    "owner_user_id",
    "notes",
)
# Only when creating: the deal and the quote a new version replaces (#121).
CREATE_ONLY = ("deal_id", "supersedes_quote_id")
# Set by the status actions (#121), never by create or PATCH.
READ_ONLY = (
    "status",
    "quote_number",
    "company_id",
    "sent_at",
    "decided_at",
    "decision_reason",
)


def invalid(field: str, reason: str = "invalid") -> ApiError:
    return ApiError(422, "invalid_field", details={"field": field, "reason": reason})


def _text(field: str, value: Any, limit: int, *, required: bool = False) -> str | None:
    if value is None:
        text = None
    elif not isinstance(value, str):
        raise invalid(field)
    else:
        text = value.strip() or None
        if text is not None and len(text) > limit:
            raise invalid(field, "too_long")
    if text is None and required:
        raise invalid(field, "required")
    return text


def _uuid(field: str, value: Any) -> UUID | None:
    if value is None or value == "":
        return None
    try:
        return value if isinstance(value, UUID) else UUID(str(value))
    except ValueError:
        raise invalid(field) from None


def _int(field: str, value: Any, maximum: int) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise invalid(field)
    if value < 0:
        raise invalid(field, "negative")
    if value > maximum:
        raise invalid(field, "too_large")
    return value


async def _exists(conn: Connection, query: str, params: Sequence[Any]) -> dict[str, Any] | None:
    cur = await conn.execute(query, params)
    row = await cur.fetchone()
    return dict(row) if row else None


async def clean(
    conn: Connection,
    ctx: OrgContext,
    values: Mapping[str, Any],
    current: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Validated columns for the given fields. `current` is None when creating."""
    allowed = EDITABLE + (CREATE_ONLY if current is None else ())
    for field in values:
        if field in READ_ONLY or (current is not None and field in CREATE_ONLY):
            raise invalid(field, "read_only")
        if field not in allowed:
            raise invalid(field, "unknown")
    out: dict[str, Any] = {}
    for field, value in values.items():
        if field == "title":
            out[field] = _text(field, value, 200, required=True)
        elif field in ("value_description", "notes"):
            out[field] = _text(field, value, 2000 if field == "value_description" else 10_000)
        elif field == "deal_id":
            out[field] = _uuid(field, value)
        elif field == "contact_person_id":
            person = _uuid(field, value)
            if person is not None and not await _exists(
                conn,
                "select 1 from people where organization_id = %s and id = %s"
                " and deleted_at is null",
                (ctx.org.id, person),
            ):
                raise invalid(field, "not_found")
            out[field] = person
        elif field == "supersedes_quote_id":
            out[field] = _uuid(field, value)
        elif field == "tier_id":
            tier = _uuid(field, value)
            if tier is not None and (current is None or current.get("tier_id") != tier):
                row = await _exists(
                    conn,
                    "select is_active from quote_tiers where organization_id = %s and id = %s"
                    " and deleted_at is null",
                    (ctx.org.id, tier),
                )
                if row is None:
                    raise invalid(field, "not_found")
                if not row["is_active"]:
                    raise invalid(field, "inactive")
            out[field] = tier
        elif field == "sponsorship_package_id":
            package = _uuid(field, value)
            if package is not None and (
                current is None or current.get("sponsorship_package_id") != package
            ):
                row = await _exists(
                    conn,
                    "select is_active from sponsorship_packages where organization_id = %s"
                    " and id = %s and deleted_at is null",
                    (ctx.org.id, package),
                )
                if row is None:
                    raise invalid(field, "not_found")
                if not row["is_active"]:
                    raise invalid(field, "inactive")
            out[field] = package
        elif field == "amount":
            if value is None or (isinstance(value, str) and not value.strip()):
                out["amount_minor"] = None
            else:
                try:
                    out["amount_minor"] = parse_swedish_amount(str(value))
                except InvalidAmount:
                    raise invalid("amount") from None
                if out["amount_minor"] < 0:
                    raise invalid("amount_minor", "negative")
        elif field == "amount_minor":
            out[field] = _int(field, value, MAX_MINOR)
        elif field == "currency":
            code = _text(field, value, 3, required=True)
            if code is None or len(code) != 3 or not code.isalpha():
                raise invalid(field)
            out[field] = code.upper()
        elif field == "billing_period":
            if value not in BILLING_PERIODS:
                raise invalid(field)
            out[field] = value
        elif field == "invoice_volume_per_month":
            out[field] = _int(field, value, 1_000_000_000)
        elif field == "binding_months":
            out[field] = _int(field, value, 600)
        elif field == "valid_until":
            if value is None or isinstance(value, date):
                out[field] = value
            else:
                try:
                    out[field] = date.fromisoformat(str(value))
                except ValueError:
                    raise invalid(field) from None
        elif field == "owner_user_id":
            owner = _uuid(field, value)
            if owner is not None and not await can_own_records(conn, ctx, owner):
                raise ApiError(422, "owner_not_assignable")
            out[field] = owner
    return out


# --- quotes --------------------------------------------------------------------------------


_LIVE_QUOTE = "select * from quotes where organization_id = %s and id = %s and deleted_at is null"
_LIVE_QUOTE_LOCK = _LIVE_QUOTE + " for update"


async def live_quote(
    conn: Connection, ctx: OrgContext, quote_id: UUID, *, lock: bool = False
) -> dict[str, Any]:
    query = _LIVE_QUOTE_LOCK if lock else _LIVE_QUOTE
    cur = await conn.execute(query, (ctx.org.id, quote_id))
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


async def get_quote_row(conn: Connection, ctx: OrgContext, quote_id: UUID) -> dict[str, Any]:
    """The quote, also from the Papperskorg (404 unless it exists in this organization)."""
    row = await fetch_one_scoped(conn, ctx, TABLE, quote_id, include_deleted=True)
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


async def _deal_for_quote(conn: Connection, ctx: OrgContext, deal_id: UUID) -> dict[str, Any]:
    cur = await conn.execute(
        "select d.*, p.kind as pipeline_kind from deals d join pipelines p"
        " on p.id = d.pipeline_id and p.organization_id = d.organization_id"
        " where d.organization_id = %s and d.id = %s and d.deleted_at is null",
        (ctx.org.id, deal_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise invalid("deal_id", "not_found")
    return dict(row)


async def assert_deal_not_lost(conn: Connection, ctx: OrgContext, deal_id: UUID) -> None:
    """409 `deal_lost` on a deal in a lost stage: reopen the deal before a new or sent
    quote (a quote "sent" on a lost deal would also move it back through
    `sync_deal_stage_from_quote`)."""
    cur = await conn.execute(
        "select 1 from deals d join pipeline_stages s"
        " on s.id = d.stage_id and s.organization_id = d.organization_id"
        " where d.organization_id = %s and d.id = %s and s.category = 'lost'",
        (ctx.org.id, deal_id),
    )
    if await cur.fetchone() is not None:
        raise ApiError(409, "deal_lost")


async def _tier_defaults(conn: Connection, ctx: OrgContext, tier_id: UUID) -> dict[str, Any]:
    cur = await conn.execute(
        "select default_amount_minor, currency, billing_period, invoice_quota_per_month,"
        " binding_months from quote_tiers where organization_id = %s and id = %s",
        (ctx.org.id, tier_id),
    )
    row = await cur.fetchone()
    if row is None:
        return {}
    return {
        "amount_minor": row["default_amount_minor"],
        "currency": row["currency"],
        "billing_period": row["billing_period"],
        "invoice_volume_per_month": row["invoice_quota_per_month"],
        "binding_months": row["binding_months"],
    }


def _check_package_fits(deal: Mapping[str, Any], cleaned: Mapping[str, Any]) -> None:
    if cleaned.get("sponsorship_package_id") is not None:
        if deal["pipeline_kind"] != "sponsorship":
            raise invalid("sponsorship_package_id", "not_sponsorship")
        if cleaned.get("tier_id") is not None:
            raise invalid("tier_id", "with_package")


async def create_quote(
    conn: Connection,
    ctx: OrgContext,
    values: Mapping[str, Any],
    *,
    status: str = "draft",
    sent_at: datetime | None = None,
    trusted: Mapping[str, Any] | None = None,
    allow_lost_deal: bool = False,
) -> dict[str, Any]:
    """A new quote on a live deal. Unset fields come from the tier (amount, currency,
    period, invoice volume, binding), then the deal (amount, currency, period, contact,
    a sponsorship deal's package); `valid_until` is today + the organization's validity
    days. `status`, `sent_at` and `trusted` (columns set without validation, e.g. a former
    member as owner) are for the backfill and #121 only, never from a request. A deal in a
    lost stage is 409 `deal_lost` unless `allow_lost_deal` (the backfill's history)."""
    if status not in STATUSES:
        raise ValueError(status)
    cleaned = await clean(conn, ctx, values, None)
    deal_id = cleaned.pop("deal_id", None)
    if deal_id is None:
        raise invalid("deal_id", "required")
    deal = await _deal_for_quote(conn, ctx, deal_id)
    if not allow_lost_deal:
        await assert_deal_not_lost(conn, ctx, deal_id)
    if deal["company_id"] is None:
        # Who the quote was for must be on record.
        raise ApiError(422, "deal_without_company")
    supersedes = cleaned.get("supersedes_quote_id")
    if supersedes is not None and not await _exists(
        conn,
        "select 1 from quotes where organization_id = %s and id = %s and deal_id = %s",
        (ctx.org.id, supersedes, deal_id),
    ):
        raise invalid("supersedes_quote_id", "not_found")
    if (
        deal["pipeline_kind"] == "sponsorship"
        and "sponsorship_package_id" not in cleaned
        and cleaned.get("tier_id") is None
    ):
        cleaned["sponsorship_package_id"] = deal.get("sponsorship_package_id")
    _check_package_fits(deal, cleaned)
    defaults: dict[str, Any] = {
        "title": default_title(deal["name"]),
        "contact_person_id": deal["primary_contact_id"],
        "amount_minor": deal["amount_minor"],
        "currency": str(deal["currency"]).strip(),
        "billing_period": deal["amount_interval"],
    }
    if cleaned.get("tier_id") is not None:
        defaults |= {
            k: v
            for k, v in (await _tier_defaults(conn, ctx, cleaned["tier_id"])).items()
            if v is not None
        }
    if "valid_until" not in cleaned:
        days = (await quote_settings(conn, ctx.org.id)).default_validity_days
        cleaned["valid_until"] = clock.today() + timedelta(days=days)
    row = {
        **defaults,
        **cleaned,
        "deal_id": deal_id,
        "company_id": deal["company_id"],
        "status": status,
        "sent_at": sent_at,
        "quote_number": await next_quote_number(conn, ctx.org.id),
        **(trusted or {}),
    }
    return dict(await insert_scoped(conn, ctx, TABLE, row))


async def update_quote(
    conn: Connection,
    ctx: OrgContext,
    quote_id: UUID,
    values: Mapping[str, Any],
    expected_updated_at: datetime,
) -> dict[str, Any]:
    """Save the given fields if nobody changed the quote since `expected_updated_at`."""
    current = await live_quote(conn, ctx, quote_id, lock=True)
    if current["updated_at"] != expected_updated_at:
        raise StaleWriteError
    cleaned = await clean(conn, ctx, values, current)
    if "tier_id" in cleaned or "sponsorship_package_id" in cleaned:
        cur = await conn.execute(
            "select p.kind as pipeline_kind from deals d join pipelines p"
            " on p.id = d.pipeline_id and p.organization_id = d.organization_id"
            " where d.organization_id = %s and d.id = %s",
            (ctx.org.id, current["deal_id"]),
        )
        deal = await cur.fetchone()
        merged = {
            column: cleaned.get(column, current[column])
            for column in ("tier_id", "sponsorship_package_id")
        }
        _check_package_fits(deal or {"pipeline_kind": None}, merged)
    if not cleaned:
        return current
    row = await update_scoped(
        conn, ctx, TABLE, quote_id, cleaned, expected_updated_at=expected_updated_at
    )
    if row is None:
        raise ApiError(404, "not_found")
    if {"valid_until", "contact_person_id"} & cleaned.keys():
        await sync_reminder(conn, ctx, quote_id)
    return dict(row)


async def sync_reminder(conn: Connection, ctx: OrgContext, quote_id: UUID) -> None:
    """The quote's expiry reminder follows its status, date, contact and Papperskorg
    state (crm.kunder.quote_reminders, #121)."""
    from crm.kunder.quote_reminders import sync_quote_reminder  # follow-ups import Kunder

    await sync_quote_reminder(conn, ctx.org.id, quote_id, actor_user_id=ctx.user.id)


async def delete_quote(conn: Connection, ctx: OrgContext, quote_id: UUID) -> None:
    if not await trash.soft_delete(conn, ctx, ENTITY, [quote_id]):
        raise ApiError(404, "not_found")
    await sync_reminder(conn, ctx, quote_id)


async def restore_quote(conn: Connection, ctx: OrgContext, quote_id: UUID) -> None:
    result = await trash.restore(conn, ctx, ENTITY, [quote_id], restore_parents=False)
    if quote_id in result.restored:
        await sync_reminder(conn, ctx, quote_id)
        return
    failure = result.failed.get(quote_id)
    if failure is None:
        raise ApiError(404, "not_found")
    code = str(failure.get("code"))
    raise ApiError(403 if code == "forbidden" else 409, code, details=failure)


# --- deal stage sync -----------------------------------------------------------------------


async def _target_stage(
    conn: Connection, ctx: OrgContext, deal: Mapping[str, Any]
) -> dict[str, Any] | None:
    """The stage a sent quote moves its deal to, in the deal's own pipeline, or None."""
    settings = await quote_settings(conn, ctx.org.id)
    if settings.sent_stage_id is not None:
        condition = sql.SQL("s.id = %s")
        param: Any = settings.sent_stage_id
    else:
        condition = sql.SQL("s.key = any(%s)")
        param = list(QUOTE_SENT_STAGE_KEYS)
    query = sql.SQL(
        "select s.id, s.pipeline_id, s.category, s.position from pipeline_stages s"
        " join pipelines p on p.id = s.pipeline_id and p.organization_id = s.organization_id"
        " where s.organization_id = %s and s.pipeline_id = %s and {}"
        " and s.deleted_at is null and p.deleted_at is null"
    ).format(condition)
    cur = await conn.execute(query, (ctx.org.id, deal["pipeline_id"], param))
    row = await cur.fetchone()
    # A deleted configured stage, one of another pipeline or a closed one: nothing to do.
    if row is None or row["category"] != "open":
        return None
    return dict(row)


async def sync_deal_stage_from_quote(
    conn: Connection, ctx: OrgContext, quote: Mapping[str, Any]
) -> dict[str, Any] | None:
    """When `quote` is sent and its deal is open in an earlier stage of its pipeline, move
    the deal forward to the "Offert skickad" stage (the `quotes.sent_stage_id` setting,
    else the pipeline's `quote_sent` or `proposal_sent` stage). Never moves a deal
    backwards, never closes or reopens one: won and lost stay a human decision. The move
    goes through the normal deal service (field history, stage hooks) with the history
    source `quote`, in the same transaction as the quote's change (`tx_id` links the
    two). Returns the moved deal row, or None when nothing moved."""
    if quote.get("status") != "sent" or quote.get("deleted_at") is not None:
        return None
    try:
        deal = await deal_service.live_deal(conn, ctx, quote["deal_id"], lock=True)
    except ApiError:
        return None  # the deal is in the Papperskorg
    if deal["_category"] != "open":
        return None
    target = await _target_stage(conn, ctx, deal)
    if target is None or target["id"] == deal["stage_id"]:
        return None
    cur = await conn.execute(
        "select position from pipeline_stages where organization_id = %s and id = %s",
        (ctx.org.id, deal["stage_id"]),
    )
    current_stage = await cur.fetchone()
    if current_stage is None or current_stage["position"] >= target["position"]:
        return None
    async with quote_source(conn):
        return await deal_service.move_deal_to_stage(
            conn, ctx, deal["id"], target["id"], expected_updated_at=deal["updated_at"]
        )


@asynccontextmanager
async def quote_source(conn: Connection) -> AsyncIterator[None]:
    """Writes inside are recorded with the history source `quote`: a deal moved because of
    one of its quotes (#119, #121). The transaction's own source is restored after."""
    cur = await conn.execute("select current_setting('app.source', true) as source")
    saved = await cur.fetchone()
    await conn.execute("select set_config('app.source', 'quote', true)")
    try:
        yield
    finally:
        await conn.execute(
            "select set_config('app.source', %s, true)",
            ((saved["source"] if saved else None) or "",),
        )


# --- presenting ----------------------------------------------------------------------------


async def present(
    conn: Connection, ctx: OrgContext, rows: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    def ids(column: str) -> list[UUID]:
        return list({row[column] for row in rows if row.get(column)})

    names = await user_names(conn, rows)
    cur = await conn.execute(
        "select d.id, d.name, d.deleted_at is not null as deleted, s.name as stage_name,"
        " s.category as stage_category from deals d left join pipeline_stages s"
        " on s.id = d.stage_id and s.organization_id = d.organization_id"
        " where d.organization_id = %s and d.id = any(%s)",
        (ctx.org.id, ids("deal_id")),
    )
    deals = {
        r["id"]: {
            "id": str(r["id"]),
            "name": r["name"],
            "deleted": r["deleted"],
            "stage": {"name": r["stage_name"], "category": r["stage_category"]},
        }
        for r in await cur.fetchall()
    }
    cur = await conn.execute(
        "select id, name, deleted_at is not null as deleted from companies"
        " where organization_id = %s and id = any(%s)",
        (ctx.org.id, ids("company_id")),
    )
    companies = {
        r["id"]: {"id": str(r["id"]), "name": r["name"], "deleted": r["deleted"]}
        for r in await cur.fetchall()
    }
    cur = await conn.execute(
        "select p.id, p.deleted_at is not null as deleted,"
        " nullif(btrim(concat_ws(' ', p.first_name, p.last_name)), '') as name"
        " from people p where p.organization_id = %s and p.id = any(%s)",
        (ctx.org.id, ids("contact_person_id")),
    )
    people = {
        r["id"]: {"id": str(r["id"]), "name": r["name"], "deleted": r["deleted"]}
        for r in await cur.fetchall()
    }
    cur = await conn.execute(
        "select id, name, is_active, deleted_at is not null as deleted from quote_tiers"
        " where organization_id = %s and id = any(%s)",
        (ctx.org.id, ids("tier_id")),
    )
    tiers = {
        r["id"]: {
            "id": str(r["id"]),
            "name": r["name"],
            "is_active": r["is_active"] and not r["deleted"],
        }
        for r in await cur.fetchall()
    }
    cur = await conn.execute(
        "select id, name, is_active from sponsorship_packages"
        " where organization_id = %s and id = any(%s)",
        (ctx.org.id, ids("sponsorship_package_id")),
    )
    packages = {
        r["id"]: {"id": str(r["id"]), "name": r["name"], "is_active": r["is_active"]}
        for r in await cur.fetchall()
    }
    cur = await conn.execute(
        "select u.id, u.display_name, m.status from users u left join memberships m"
        " on m.user_id = u.id and m.organization_id = %s where u.id = any(%s)",
        (ctx.org.id, ids("owner_user_id")),
    )
    owners = {
        r["id"]: {"id": str(r["id"]), "name": r["display_name"], "active": r["status"] == "active"}
        for r in await cur.fetchall()
    }

    # "Ersätter" and "Ersatt av" (#121): the quote this one replaces (even from the
    # Papperskorg) and the newest live quote that replaces this one.
    cur = await conn.execute(
        "select id, quote_number, deleted_at is not null as deleted from quotes"
        " where organization_id = %s and id = any(%s)",
        (ctx.org.id, ids("supersedes_quote_id")),
    )
    replaced = {
        r["id"]: {"id": str(r["id"]), "quote_number": r["quote_number"], "deleted": r["deleted"]}
        for r in await cur.fetchall()
    }
    cur = await conn.execute(
        "select distinct on (supersedes_quote_id) supersedes_quote_id, id, quote_number"
        " from quotes where organization_id = %s and supersedes_quote_id = any(%s)"
        " and deleted_at is null order by supersedes_quote_id, created_at desc, id desc",
        (ctx.org.id, [row["id"] for row in rows]),
    )
    successors = {
        r["supersedes_quote_id"]: {"id": str(r["id"]), "quote_number": r["quote_number"]}
        for r in await cur.fetchall()
    }

    def iso(value: date | datetime | None) -> str | None:
        return value.isoformat() if value is not None else None

    def ref(value: UUID | None) -> str | None:
        return str(value) if value is not None else None

    out = []
    for row in rows:
        out.append(
            {
                "id": str(row["id"]),
                "quote_number": row["quote_number"],
                "title": row["title"],
                "status": row["status"],
                "deal_id": str(row["deal_id"]),
                "deal": deals.get(row["deal_id"]),
                "company_id": str(row["company_id"]),
                "company": companies.get(row["company_id"]),
                "contact_person_id": ref(row["contact_person_id"]),
                "contact_person": people.get(row["contact_person_id"]),
                "supersedes_quote_id": ref(row["supersedes_quote_id"]),
                "supersedes": replaced.get(row["supersedes_quote_id"]),
                "superseded_by": successors.get(row["id"]),
                # What a member may do next (crm.kunder.quote_status); nothing on a quote
                # in the Papperskorg.
                "allowed_actions": []
                if row.get("deleted_at") is not None
                else allowed_actions(row["status"], superseded=row["id"] in successors),
                "tier_id": ref(row["tier_id"]),
                "tier": tiers.get(row["tier_id"]),
                "sponsorship_package_id": ref(row["sponsorship_package_id"]),
                "sponsorship_package": packages.get(row["sponsorship_package_id"]),
                "amount_minor": row["amount_minor"],
                "currency": str(row["currency"]).strip(),
                "billing_period": row["billing_period"],
                "value_description": row["value_description"],
                "invoice_volume_per_month": row["invoice_volume_per_month"],
                "binding_months": row["binding_months"],
                "valid_until": iso(row["valid_until"]),
                "sent_at": iso(row["sent_at"]),
                "decided_at": iso(row["decided_at"]),
                "decision_reason": row["decision_reason"],
                "owner_user_id": ref(row["owner_user_id"]),
                "owner": owners.get(row["owner_user_id"]),
                "notes": row["notes"],
                "created_at": row["created_at"].isoformat(),
                "updated_at": row["updated_at"].isoformat(),
                **audit_fields(row, names),
            }
        )
    return out


# --- listing -------------------------------------------------------------------------------

# Sort keys: an expression that is never null (so keyset pagination stays a plain row
# comparison) and the type its cursor value is cast to.
SORTS: dict[str, tuple[str, str]] = {
    "quote_number": ("q.quote_number", "text"),
    "title": ("q.title", "text"),
    "status": ("q.status", "text"),
    "amount_minor": ("coalesce(q.amount_minor, -1)", "bigint"),
    "currency": ("q.currency::text", "text"),
    "billing_period": ("q.billing_period", "text"),
    "invoice_volume_per_month": ("coalesce(q.invoice_volume_per_month, -1)", "integer"),
    "binding_months": ("coalesce(q.binding_months, -1)::integer", "integer"),
    "valid_until": ("coalesce(q.valid_until, 'infinity'::date)", "date"),
    "sent_at": ("coalesce(q.sent_at, '-infinity'::timestamptz)", "timestamptz"),
    "decided_at": ("coalesce(q.decided_at, '-infinity'::timestamptz)", "timestamptz"),
    "created_at": ("q.created_at", "timestamptz"),
    "updated_at": ("q.updated_at", "timestamptz"),
}

OWNER_MISSING_SQL = (
    "(q.owner_user_id is null or not exists (select 1 from memberships m"
    " where m.organization_id = q.organization_id and m.user_id = q.owner_user_id"
    " and m.status = 'active'))"
)


def encode_cursor(value: str, id_: UUID) -> str:
    """The last row's sort value (as Postgres text, so `infinity` survives) and id."""
    raw = json.dumps([value, str(id_)], separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[str, UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        value, id_ = json.loads(raw)
        if not isinstance(value, str) or len(value) > 500:
            raise ValueError
        return value, UUID(id_)
    except (ValueError, TypeError, binascii.Error, json.JSONDecodeError):
        raise invalid("cursor") from None


async def list_quotes(
    conn: Connection,
    ctx: OrgContext,
    *,
    statuses: Sequence[str] = (),
    tier_id: UUID | None = None,
    owner_user_id: UUID | None = None,
    owner_missing: bool = False,
    deal_id: UUID | None = None,
    company_id: UUID | None = None,
    valid_until_from: date | None = None,
    valid_until_to: date | None = None,
    valid_within_days: int | None = None,
    sort: str = "created_at",
    descending: bool = True,
    cursor: str | None = None,
    limit: int = 50,
) -> tuple[list[dict[str, Any]], str | None]:
    """Live quotes of the organization, a page at a time; returns (quotes, next cursor)."""
    if sort not in SORTS:
        raise invalid("sort")
    for status in statuses:
        if status not in STATUSES:
            raise invalid("status")
    expr, cast = SORTS[sort]
    sort_sql = sql.SQL(expr)  # trusted: one of SORTS
    conditions: list[sql.Composable] = [
        sql.SQL("q.organization_id = %(org)s and q.deleted_at is null")
    ]
    params: dict[str, Any] = {"org": ctx.org.id, "limit": limit + 1}
    if statuses:
        conditions.append(sql.SQL("q.status = any(%(statuses)s)"))
        params["statuses"] = list(statuses)
    for name, value in (
        ("tier_id", tier_id),
        ("owner_user_id", owner_user_id),
        ("deal_id", deal_id),
        ("company_id", company_id),
    ):
        if value is not None:
            conditions.append(
                sql.SQL("q.{} = {}").format(sql.Identifier(name), sql.Placeholder(name))
            )
            params[name] = value
    if owner_missing:
        conditions.append(sql.SQL(OWNER_MISSING_SQL))
    if valid_until_from is not None:
        conditions.append(sql.SQL("q.valid_until >= %(valid_from)s"))
        params["valid_from"] = valid_until_from
    if valid_until_to is not None:
        conditions.append(sql.SQL("q.valid_until <= %(valid_to)s"))
        params["valid_to"] = valid_until_to
    if valid_within_days is not None:
        today = clock.today()
        conditions.append(sql.SQL("q.valid_until between %(within_from)s and %(within_to)s"))
        params["within_from"] = today
        params["within_to"] = today + timedelta(days=valid_within_days)
    if cursor is not None:
        value, after_id = decode_cursor(cursor)
        conditions.append(
            sql.SQL("({sort}, q.id) {op} (%(cursor_value)s::{cast}, %(cursor_id)s)").format(
                sort=sort_sql, op=sql.SQL("<" if descending else ">"), cast=sql.SQL(cast)
            )
        )
        params["cursor_value"] = value
        params["cursor_id"] = after_id
    direction = sql.SQL("desc" if descending else "asc")
    query = sql.SQL(
        "select q.*, ({sort})::text as _sort from quotes q where {where}"
        " order by {sort} {dir}, q.id {dir} limit %(limit)s"
    ).format(sort=sort_sql, where=sql.SQL(" and ").join(conditions), dir=direction)
    cur = await conn.execute(query, params)
    rows = [dict(row) for row in await cur.fetchall()]
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        last = rows[-1]
        next_cursor = encode_cursor(last["_sort"], last["id"])
    return await present(conn, ctx, rows), next_cursor


async def ensure_live_parent(conn: Connection, ctx: OrgContext, table: str, id_: UUID) -> None:
    """404 unless the deal or company exists in this organization (the Papperskorg too)."""
    query = {
        "deals": "select 1 from deals where organization_id = %s and id = %s",
        "companies": "select 1 from companies where organization_id = %s and id = %s",
    }[table]
    if not await _exists(conn, query, (ctx.org.id, id_)):
        raise ApiError(404, "not_found")


# --- the deal's timeline ---------------------------------------------------------------------

_KEYS = {
    "created": "kunder.child.quoteAdded",
    "deleted": "kunder.child.quoteRemoved",
    "restored": "kunder.child.quoteRestored",
}


# Edits that also show on the Affär (#120). Plain values show "från … till …" (money is
# formatted by the client: `money` + `currency`); ids (tier, contact, owner) show the field
# only, and the old -> new values are on the quote's own Historik.
_VALUE_FIELDS = ("title", "amount_minor", "currency", "valid_until")
_NAMED_FIELDS = (
    "tier_id",
    "sponsorship_package_id",
    "billing_period",
    "contact_person_id",
    "owner_user_id",
)
DEAL_TIMELINE_FIELDS = ("status", *_VALUE_FIELDS, *_NAMED_FIELDS)


def _plain(value: Any) -> str | int:
    return "" if value is None else value if isinstance(value, int) else str(value)


async def _describe_quote(conn: Connection, event: ChildEvent) -> Description | None:
    row = event.snapshot or event.child
    params: dict[str, Any] = {"number": row["quote_number"], "title": row["title"]}
    if event.change is not None:
        field, old, new = event.change
        if field == "status":
            return (
                Description(f"kunder.child.quoteStatus.{new}", params) if new in STATUSES else None
            )
        spec = QUOTE.fields.get(field)
        if spec is None:
            return None
        params["field"] = spec.label_key
        if field not in _VALUE_FIELDS:
            return Description("kunder.child.quoteChanged", params)
        params |= {"old": _plain(old), "new": _plain(new)}
        if field == "amount_minor":
            params |= {"money": 1, "currency": row["currency"]}
        return Description("kunder.child.quoteChangedFromTo", params)
    key = _KEYS.get(event.action)
    return Description(key, params) if key else None


register_child_timeline_source(
    "quote", "deal", "deal_id", _describe_quote, fields=DEAL_TIMELINE_FIELDS
)
