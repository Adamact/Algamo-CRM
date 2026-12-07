"""Sponsorship packages, seasons and contributions on sponsorship deals (#49).

- `sponsorship_packages` (Sponsorpaket): Guld, Silver, … per organization, ordered, can
  be deactivated (it stays on existing deals, shown as "(inaktiv)").
- `deals.sponsorship_package_id` and `deals.season` (`2026/27`): only on deals in a
  pipeline of kind `sponsorship` (`check_deal_values`, called by crm.kunder.deals).
- `deal_contributions` (Bidrag): money, products, services and discounts. While a deal
  has live contributions its amount is their sum, one-time, recalculated in the same
  transaction (`recalculate_deal_amount`), and cannot be edited directly.

Contribution events show on the deal's timeline as child events; the recalculated amount
is an ordinary deal change, so it reaches the company's history through the related
source (#40).
"""

import re
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from psycopg import sql
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, field_validator

from crm.core import clock
from crm.core.errors import ApiError
from crm.domain.money import MAX_MINOR
from crm.entities import soft_delete as trash
from crm.entities.registry import REGISTRY, EntityType, FieldSpec
from crm.kunder.templates import register_template_part
from crm.kunder.timeline_children import ChildEvent, Description, register_child_timeline_source
from crm.tenant.context import OrgContext
from crm.tenant.scoped import insert_scoped, update_scoped
from crm.tenant.tx import Connection

ContributionType = Literal["money", "product", "service", "discount"]
CONTRIBUTION_TYPES: tuple[str, ...] = ("money", "product", "service", "discount")
SEASON = re.compile(r"^(\d{4})/(\d{2})$")
SPONSORSHIP_FIELDS = ("sponsorship_package_id", "season")

DEFAULT_PACKAGES = ("Guld", "Silver", "Brons", "Supporter")

REGISTRY.register(
    EntityType(
        entity_type="sponsorship_package",
        table="sponsorship_packages",
        label_key="entities.sponsorship_package",
        display_sql="name",
        href_template="/o/{org_slug}/settings/sponsor-packages",
        fields={
            "name": FieldSpec("fields.sponsorship_package.name", "text"),
            "description": FieldSpec("fields.sponsorship_package.description", "longtext"),
            "min_amount_minor": FieldSpec("fields.sponsorship_package.min_amount", "money_minor"),
            "default_obligations": FieldSpec(
                "fields.sponsorship_package.default_obligations", "json"
            ),
            "is_active": FieldSpec("fields.sponsorship_package.is_active", "boolean"),
        },
        unique_constraints={"sponsorship_packages_name_key": ("name",)},
        soft_deletable=True,
    )
)

REGISTRY.register(
    EntityType(
        entity_type="deal_contribution",
        table="deal_contributions",
        label_key="entities.deal_contribution",
        display_sql="description",
        href_template="/o/{org_slug}/deals",
        fields={
            "deal_id": FieldSpec("fields.deal_contribution.deal", "relation", relation_to="deal"),
            "type": FieldSpec("fields.deal_contribution.type", "select", CONTRIBUTION_TYPES),
            "description": FieldSpec("fields.deal_contribution.description", "text"),
            "estimated_value_minor": FieldSpec(
                "fields.deal_contribution.estimated_value", "money_minor"
            ),
            "status": FieldSpec(
                "fields.deal_contribution.status", "select", ("promised", "received")
            ),
            "received_at": FieldSpec("fields.deal_contribution.received_at", "date"),
        },
        soft_deletable=True,
    )
)


# Mottaget värde (#49): the received contributions' value, read-only, in lists and filters.
REGISTRY.add_field(
    "deal",
    "received_value_minor",
    FieldSpec(
        "fields.deal.received_value",
        "money_minor",
        computed=True,
        sortable=True,
        filterable=True,
        sql_expr=sql.SQL(
            "(select coalesce(sum(c.estimated_value_minor), 0) from deal_contributions c"
            " where c.organization_id = t.organization_id and c.deal_id = t.id"
            " and c.deleted_at is null and c.status = 'received')"
        ),
    ),
)


def invalid(field: str, reason: str = "invalid") -> ApiError:
    return ApiError(422, "invalid_field", details={"field": field, "reason": reason})


def parse_season(value: Any) -> str | None:
    """`2026/27` (consecutive years) or None; anything else is invalid."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    match = SEASON.match(str(value).strip())
    if not match or (int(match.group(1)) + 1) % 100 != int(match.group(2)):
        raise invalid("season")
    return match.group(0)


async def pipeline_kind(conn: Connection, ctx: OrgContext, pipeline_id: UUID) -> str | None:
    cur = await conn.execute(
        "select kind from pipelines where organization_id = %s and id = %s",
        (ctx.org.id, pipeline_id),
    )
    row = await cur.fetchone()
    return row["kind"] if row else None


async def has_contributions(conn: Connection, ctx: OrgContext, deal_id: UUID) -> bool:
    cur = await conn.execute(
        "select exists (select 1 from deal_contributions where organization_id = %s"
        " and deal_id = %s and deleted_at is null) as found",
        (ctx.org.id, deal_id),
    )
    row = await cur.fetchone()
    return bool(row and row["found"])


async def check_deal_values(
    conn: Connection,
    ctx: OrgContext,
    pipeline_id: UUID,
    cleaned: Mapping[str, Any],
    current: Mapping[str, Any] | None,
) -> None:
    """The sponsorship rules for a deal create or edit (crm.kunder.deals calls this):
    package and season only in sponsorship pipelines; a newly chosen package must be
    active; no direct amount edit while contributions decide it."""
    setting = [f for f in SPONSORSHIP_FIELDS if cleaned.get(f) is not None]
    if setting and await pipeline_kind(conn, ctx, pipeline_id) != "sponsorship":
        raise invalid(setting[0], "not_sponsorship")
    package = cleaned.get("sponsorship_package_id")
    if package is not None and (
        current is None or current.get("sponsorship_package_id") != package
    ):
        cur = await conn.execute(
            "select is_active from sponsorship_packages where organization_id = %s and id = %s"
            " and deleted_at is null",
            (ctx.org.id, package),
        )
        row = await cur.fetchone()
        if row is None:
            raise invalid("sponsorship_package_id", "not_found")
        if not row["is_active"]:
            raise invalid("sponsorship_package_id", "inactive")
    changed = (
        [
            f
            for f in ("amount_minor", "amount_interval")
            if f in cleaned and cleaned[f] != current[f]
        ]
        if current is not None
        else []
    )
    if changed and current is not None and await has_contributions(conn, ctx, current["id"]):
        raise invalid("amount_minor", "from_contributions")


async def recalculate_deal_amount(conn: Connection, ctx: OrgContext, deal_id: UUID) -> None:
    """While the deal has live contributions its amount is their sum, one-time; the change
    is an ordinary (historized) deal update. Without contributions the amount is left as
    it is."""
    cur = await conn.execute(
        "select count(*) as n, coalesce(sum(estimated_value_minor), 0) as total"
        " from deal_contributions where organization_id = %s and deal_id = %s"
        " and deleted_at is null",
        (ctx.org.id, deal_id),
    )
    row = await cur.fetchone()
    if row is None or row["n"] == 0:
        return
    await conn.execute(
        "update deals set amount_minor = %s, amount_interval = 'one_time', updated_by_user_id = %s"
        " where organization_id = %s and id = %s"
        " and (amount_minor is distinct from %s or amount_interval <> 'one_time')",
        (int(row["total"]), ctx.user.id, ctx.org.id, deal_id, int(row["total"])),
    )


# --- packages -------------------------------------------------------------------------------


class Obligation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    type: str = Field(max_length=50)
    description: str = Field(max_length=500)
    due_offset_days: int | None = Field(default=None, ge=0, le=3650)


class PackageInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    min_amount_minor: int | None = Field(default=None, ge=0, le=MAX_MINOR)
    default_obligations: list[Obligation] | None = Field(default=None, max_length=50)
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


def _package(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "description": row["description"],
        "min_amount_minor": row["min_amount_minor"],
        "default_obligations": row["default_obligations"],
        "position": row["position"],
        "is_active": row["is_active"],
    }


async def list_packages(conn: Connection, ctx: OrgContext) -> list[dict[str, Any]]:
    cur = await conn.execute(
        "select * from sponsorship_packages where organization_id = %s and deleted_at is null"
        " order by position, name, id",
        (ctx.org.id,),
    )
    return [_package(row) for row in await cur.fetchall()]


async def _live_package(conn: Connection, ctx: OrgContext, package_id: UUID) -> dict[str, Any]:
    cur = await conn.execute(
        "select * from sponsorship_packages where organization_id = %s and id = %s"
        " and deleted_at is null",
        (ctx.org.id, package_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


async def _name_free(
    conn: Connection, ctx: OrgContext, name: str, except_id: UUID | None = None
) -> None:
    cur = await conn.execute(
        "select 1 from sponsorship_packages where organization_id = %s and deleted_at is null"
        " and lower(name) = lower(%s) and id is distinct from %s",
        (ctx.org.id, name, except_id),
    )
    if await cur.fetchone():
        raise ApiError(409, "package_name_taken")


def _values(body: PackageInput) -> dict[str, Any]:
    values = body.model_dump(exclude_unset=True)
    if "default_obligations" in values:
        values["default_obligations"] = [
            o.model_dump(mode="json", exclude_none=True) for o in body.default_obligations or []
        ]
    return values


async def create_package(conn: Connection, ctx: OrgContext, body: PackageInput) -> dict[str, Any]:
    if body.name is None:
        raise invalid("name", "required")
    await _name_free(conn, ctx, body.name)
    cur = await conn.execute(
        "select coalesce(max(position), 0) + 1 as next from sponsorship_packages"
        " where organization_id = %s",
        (ctx.org.id,),
    )
    row = await cur.fetchone()
    values = {**_values(body), "position": row["next"] if row else 1}
    if "default_obligations" in values:
        values["default_obligations"] = Jsonb(values["default_obligations"])
    return _package(await insert_scoped(conn, ctx, "sponsorship_packages", values))


async def update_package(
    conn: Connection, ctx: OrgContext, package_id: UUID, body: PackageInput
) -> dict[str, Any]:
    await _live_package(conn, ctx, package_id)
    values = _values(body)
    if values.get("name") is None:
        values.pop("name", None)
    else:
        await _name_free(conn, ctx, values["name"], package_id)
    if "default_obligations" in values:
        values["default_obligations"] = Jsonb(values["default_obligations"])
    if not values:
        return _package(await _live_package(conn, ctx, package_id))
    row = await update_scoped(conn, ctx, "sponsorship_packages", package_id, values)
    if row is None:
        raise ApiError(404, "not_found")
    return _package(row)


async def delete_package(conn: Connection, ctx: OrgContext, package_id: UUID) -> None:
    """A package that deals use is only deactivated; an unused one is soft-deleted."""
    await _live_package(conn, ctx, package_id)
    cur = await conn.execute(
        "select exists (select 1 from deals where organization_id = %s"
        " and sponsorship_package_id = %s and deleted_at is null) as used",
        (ctx.org.id, package_id),
    )
    row = await cur.fetchone()
    if row and row["used"]:
        raise ApiError(409, "package_in_use")
    await conn.execute(
        "update sponsorship_packages set deleted_at = now(), deleted_by_user_id = %s,"
        " updated_by_user_id = %s where organization_id = %s and id = %s",
        (ctx.user.id, ctx.user.id, ctx.org.id, package_id),
    )


async def reorder_packages(
    conn: Connection, ctx: OrgContext, ids: Sequence[UUID]
) -> list[dict[str, Any]]:
    current = {p["id"] for p in await list_packages(conn, ctx)}
    if {str(i) for i in ids} != current or len(ids) != len(current):
        raise invalid("ids", "mismatch")
    for position, package_id in enumerate(ids, start=1):
        await conn.execute(
            "update sponsorship_packages set position = %s where organization_id = %s and id = %s"
            " and position <> %s",
            (position, ctx.org.id, package_id, position),
        )
    return await list_packages(conn, ctx)


async def seed_packages(conn: Connection, org_id: UUID) -> None:
    """The sponsorship template's packages (idempotent; runs as the system actor)."""
    for position, name in enumerate(DEFAULT_PACKAGES, start=1):
        await conn.execute(
            "insert into sponsorship_packages (organization_id, name, position)"
            " select %s, %s, %s where not exists (select 1 from sponsorship_packages"
            " where organization_id = %s and lower(name) = lower(%s) and deleted_at is null)",
            (org_id, name, position, org_id, name),
        )


register_template_part("sponsorship", seed_packages)


# --- contributions ----------------------------------------------------------------------------


class ContributionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: ContributionType | None = None
    description: str | None = Field(default=None, max_length=1000)
    estimated_value_minor: int | None = Field(default=None, ge=0, le=MAX_MINOR)
    status: Literal["promised", "received"] | None = None
    received_at: date | None = None

    @field_validator("description")
    @classmethod
    def _description(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not 1 <= len(value) <= 500:
            raise ValueError("length")
        return value


def _contribution(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "deal_id": str(row["deal_id"]),
        "type": row["type"],
        "description": row["description"],
        "estimated_value_minor": row["estimated_value_minor"],
        "status": row["status"],
        "received_at": row["received_at"].isoformat() if row["received_at"] else None,
        "position": row["position"],
        "deleted_at": row["deleted_at"].isoformat() if row["deleted_at"] else None,
    }


async def sponsorship_deal(conn: Connection, ctx: OrgContext, deal_id: UUID) -> dict[str, Any]:
    """A live deal of this organization in a sponsorship pipeline (404 / 422 otherwise)."""
    cur = await conn.execute(
        "select d.id, d.currency, p.kind from deals d join pipelines p"
        " on p.id = d.pipeline_id and p.organization_id = d.organization_id"
        " where d.organization_id = %s and d.id = %s and d.deleted_at is null",
        (ctx.org.id, deal_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    if row["kind"] != "sponsorship":
        raise invalid("deal_id", "not_sponsorship")
    return dict(row)


async def list_contributions(
    conn: Connection, ctx: OrgContext, deal_id: UUID
) -> list[dict[str, Any]]:
    cur = await conn.execute(
        "select * from deal_contributions where organization_id = %s and deal_id = %s"
        " and deleted_at is null order by position, created_at, id",
        (ctx.org.id, deal_id),
    )
    return [_contribution(row) for row in await cur.fetchall()]


def _today(ctx: OrgContext) -> date:
    return clock.today(ZoneInfo(ctx.org.time_zone or "Europe/Stockholm"))


def _received(values: dict[str, Any], ctx: OrgContext, current: Mapping[str, Any] | None) -> None:
    """Mottaget sets received_at to today (org time zone) unless a date is given; back to
    Utlovat clears it."""
    status = values.get("status", current["status"] if current else "promised")
    if status == "received":
        if values.get("received_at") is None and (current is None or not current["received_at"]):
            values["received_at"] = _today(ctx)
    elif "status" in values:
        values["received_at"] = None


async def create_contribution(
    conn: Connection, ctx: OrgContext, deal_id: UUID, body: ContributionInput
) -> dict[str, Any]:
    await sponsorship_deal(conn, ctx, deal_id)
    if body.type is None:
        raise invalid("type", "required")
    if body.description is None:
        raise invalid("description", "required")
    values = body.model_dump(exclude_none=True)
    _received(values, ctx, None)
    cur = await conn.execute(
        "select coalesce(max(position), 0) + 1 as next from deal_contributions"
        " where organization_id = %s and deal_id = %s",
        (ctx.org.id, deal_id),
    )
    row = await cur.fetchone()
    inserted = await insert_scoped(
        conn,
        ctx,
        "deal_contributions",
        {**values, "deal_id": deal_id, "position": row["next"] if row else 1},
    )
    await recalculate_deal_amount(conn, ctx, deal_id)
    return _contribution(inserted)


async def _live_contribution(
    conn: Connection, ctx: OrgContext, deal_id: UUID, contribution_id: UUID, *, deleted: bool
) -> dict[str, Any]:
    cur = await conn.execute(
        sql.SQL(
            "select * from deal_contributions where organization_id = %s and deal_id = %s"
            " and id = %s and deleted_at is {} null"
        ).format(sql.SQL("not" if deleted else "")),
        (ctx.org.id, deal_id, contribution_id),
    )
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


async def update_contribution(
    conn: Connection,
    ctx: OrgContext,
    deal_id: UUID,
    contribution_id: UUID,
    body: ContributionInput,
) -> dict[str, Any]:
    await sponsorship_deal(conn, ctx, deal_id)
    current = await _live_contribution(conn, ctx, deal_id, contribution_id, deleted=False)
    values = body.model_dump(exclude_unset=True)
    for required in ("type", "description", "status"):
        if required in values and values[required] is None:
            raise invalid(required, "required")
    _received(values, ctx, current)
    row = await update_scoped(conn, ctx, "deal_contributions", contribution_id, values)
    if row is None:
        raise ApiError(404, "not_found")
    await recalculate_deal_amount(conn, ctx, deal_id)
    return _contribution(row)


async def delete_contribution(
    conn: Connection, ctx: OrgContext, deal_id: UUID, contribution_id: UUID
) -> None:
    await sponsorship_deal(conn, ctx, deal_id)
    await _live_contribution(conn, ctx, deal_id, contribution_id, deleted=False)
    await conn.execute(
        "update deal_contributions set deleted_at = now(), deleted_by_user_id = %s,"
        " updated_by_user_id = %s where organization_id = %s and id = %s",
        (ctx.user.id, ctx.user.id, ctx.org.id, contribution_id),
    )
    await recalculate_deal_amount(conn, ctx, deal_id)


async def restore_contribution(
    conn: Connection, ctx: OrgContext, deal_id: UUID, contribution_id: UUID
) -> dict[str, Any]:
    await sponsorship_deal(conn, ctx, deal_id)
    deleted = await _live_contribution(conn, ctx, deal_id, contribution_id, deleted=True)
    trash.ensure_may_restore(ctx, deleted["deleted_by_user_id"])
    cur = await conn.execute(
        "update deal_contributions set deleted_at = null, deleted_by_user_id = null,"
        " updated_by_user_id = %s where organization_id = %s and id = %s returning *",
        (ctx.user.id, ctx.org.id, contribution_id),
    )
    row = await cur.fetchone()
    await recalculate_deal_amount(conn, ctx, deal_id)
    if row is None:  # pragma: no cover - checked above
        raise ApiError(404, "not_found")
    return _contribution(row)


# --- the deal's timeline ----------------------------------------------------------------------

_KEYS = {
    "created": "kunder.child.contributionAdded",
    "deleted": "kunder.child.contributionRemoved",
    "restored": "kunder.child.contributionRestored",
}


async def _describe_contribution(conn: Connection, event: ChildEvent) -> Description | None:
    key = _KEYS.get(event.action)
    if key is None:
        return None
    row = event.snapshot or event.child
    # One catalogue key per type, so the type's Swedish name is in the sentence (R5).
    return Description(f"{key}.{row['type']}", {"description": row["description"]})


register_child_timeline_source("deal_contribution", "deal", "deal_id", _describe_contribution)
