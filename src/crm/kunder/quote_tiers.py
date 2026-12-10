"""Quote tiers (Offertnivåer, #119): the organization's standard offerings, e.g. Älgamo's
Kontroll 100/300/750/1500 and Enterprise.

A tier carries defaults that a new quote copies (amount, currency, billing period,
invoice quota, binding period); editing or deactivating a tier never changes existing
quotes. A tier that quotes use cannot be deleted, only deactivated (409 `tier_in_use`).
Sponsorship deals use their sponsorship packages (#49) instead of tiers.
"""

from collections.abc import Mapping, Sequence
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from crm.core.errors import ApiError
from crm.domain.money import MAX_MINOR
from crm.entities.registry import REGISTRY, EntityType, FieldSpec
from crm.tenant.context import OrgContext
from crm.tenant.scoped import insert_scoped, update_scoped
from crm.tenant.tx import Connection

TABLE = "quote_tiers"
ENTITY = "quote_tier"
BILLING_PERIODS = ("one_time", "monthly", "yearly")
BillingPeriod = Literal["one_time", "monthly", "yearly"]

REGISTRY.register(
    EntityType(
        entity_type=ENTITY,
        table=TABLE,
        label_key="entities.quote_tier",
        display_sql="name",
        href_template="/o/{org_slug}/settings",
        fields={
            "name": FieldSpec("fields.quote_tier.name", "text"),
            "description": FieldSpec("fields.quote_tier.description", "longtext"),
            "default_amount_minor": FieldSpec("fields.quote_tier.default_amount", "money_minor"),
            "currency": FieldSpec("fields.quote_tier.currency", "text"),
            "billing_period": FieldSpec(
                "fields.quote_tier.billing_period", "select", BILLING_PERIODS
            ),
            "invoice_quota_per_month": FieldSpec("fields.quote_tier.invoice_quota", "text"),
            "binding_months": FieldSpec("fields.quote_tier.binding_months", "text"),
            "is_active": FieldSpec("fields.quote_tier.is_active", "boolean"),
        },
        unique_constraints={"quote_tiers_name_key": ("name",)},
        soft_deletable=True,
    )
)


class TierInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    default_amount_minor: int | None = Field(default=None, ge=0, le=MAX_MINOR)
    currency: str | None = Field(default=None, pattern=r"^[A-Za-z]{3}$")
    billing_period: BillingPeriod | None = None
    invoice_quota_per_month: int | None = Field(default=None, ge=0, le=1_000_000_000)
    binding_months: int | None = Field(default=None, ge=0, le=600)
    is_active: bool | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not 1 <= len(value) <= 100:
            raise ValueError("length")
        return value

    @field_validator("currency")
    @classmethod
    def _currency(cls, value: str | None) -> str | None:
        return value.upper() if value is not None else None


def present_tier(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "description": row["description"],
        "default_amount_minor": row["default_amount_minor"],
        "currency": row["currency"],
        "billing_period": row["billing_period"],
        "invoice_quota_per_month": row["invoice_quota_per_month"],
        "binding_months": row["binding_months"],
        "position": row["position"],
        "is_active": row["is_active"],
        "updated_at": row["updated_at"].isoformat(),
    }


async def list_tiers(conn: Connection, ctx: OrgContext) -> list[dict[str, Any]]:
    cur = await conn.execute(
        "select * from quote_tiers where organization_id = %s and deleted_at is null"
        " order by position, name, id",
        (ctx.org.id,),
    )
    return [present_tier(row) for row in await cur.fetchall()]


async def live_tier(conn: Connection, ctx: OrgContext, tier_id: UUID) -> dict[str, Any]:
    cur = await conn.execute(
        "select * from quote_tiers where organization_id = %s and id = %s and deleted_at is null",
        (ctx.org.id, tier_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


async def _name_free(
    conn: Connection, ctx: OrgContext, name: str, except_id: UUID | None = None
) -> None:
    cur = await conn.execute(
        "select 1 from quote_tiers where organization_id = %s and deleted_at is null"
        " and lower(name) = lower(%s) and id is distinct from %s",
        (ctx.org.id, name, except_id),
    )
    if await cur.fetchone():
        raise ApiError(409, "tier_name_taken")


async def create_tier(conn: Connection, ctx: OrgContext, body: TierInput) -> dict[str, Any]:
    if body.name is None:
        raise ApiError(422, "invalid_field", details={"field": "name", "reason": "required"})
    await _name_free(conn, ctx, body.name)
    cur = await conn.execute(
        "select coalesce(max(position), 0) + 1 as next from quote_tiers where organization_id = %s",
        (ctx.org.id,),
    )
    row = await cur.fetchone()
    values = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None} | {
        "position": row["next"] if row else 1
    }
    return present_tier(await insert_scoped(conn, ctx, TABLE, values))


async def update_tier(
    conn: Connection, ctx: OrgContext, tier_id: UUID, body: TierInput
) -> dict[str, Any]:
    """Only the tier changes; quotes keep the values they copied."""
    await live_tier(conn, ctx, tier_id)
    values = body.model_dump(exclude_unset=True)
    for required in ("name", "currency", "billing_period", "is_active"):
        if required in values and values[required] is None:
            values.pop(required)
    if "name" in values:
        await _name_free(conn, ctx, values["name"], tier_id)
    if not values:
        return present_tier(await live_tier(conn, ctx, tier_id))
    row = await update_scoped(conn, ctx, TABLE, tier_id, values)
    if row is None:
        raise ApiError(404, "not_found")
    return present_tier(row)


async def delete_tier(conn: Connection, ctx: OrgContext, tier_id: UUID) -> None:
    """Soft delete of an unused tier; one that any quote names is only deactivated."""
    await live_tier(conn, ctx, tier_id)
    cur = await conn.execute(
        "select exists (select 1 from quotes where organization_id = %s and tier_id = %s"
        " and deleted_at is null) as used",
        (ctx.org.id, tier_id),
    )
    row = await cur.fetchone()
    if row and row["used"]:
        raise ApiError(409, "tier_in_use")
    await conn.execute(
        "update quote_tiers set deleted_at = now(), deleted_by_user_id = %s,"
        " updated_by_user_id = %s where organization_id = %s and id = %s and deleted_at is null",
        (ctx.user.id, ctx.user.id, ctx.org.id, tier_id),
    )


async def reorder_tiers(
    conn: Connection, ctx: OrgContext, ids: Sequence[UUID]
) -> list[dict[str, Any]]:
    current = {t["id"] for t in await list_tiers(conn, ctx)}
    if {str(i) for i in ids} != current or len(ids) != len(current):
        raise ApiError(422, "invalid_field", details={"field": "ids", "reason": "mismatch"})
    for position, tier_id in enumerate(ids, start=1):
        await conn.execute(
            "update quote_tiers set position = %s where organization_id = %s and id = %s"
            " and position <> %s",
            (position, ctx.org.id, tier_id, position),
        )
    return await list_tiers(conn, ctx)
