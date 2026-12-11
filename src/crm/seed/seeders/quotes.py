"""Seeder `quotes`: offert tiers and fictional quotes (#119).

- Demo Programvara AB (the SaaS seller): tiers "Kontroll 100", "Kontroll 300",
  "Kontroll 750", "Kontroll 1500" and "Enterprise" (no amount, "pris enligt offert").
  Only "från 990 kr/mån" is a public figure; the other amounts are placeholders.
- Demo Partnerförening: sponsorship quotes name the sponsorship packages (#49); the seed
  adds "Produktsponsor" next to the template's Guld, Silver, Brons and Supporter.
- Every organization: a sent quote for up to four deals in "Offert skickad" and a draft
  for up to two other open deals, on the seeded fictional companies.

Re-running without --reset changes nothing (a deal with a quote is left alone).
"""

import random
from datetime import timedelta
from uuid import UUID

from crm.kunder.quotes import default_title
from crm.seed.runner import SeedContext, Seeder

# (name, amount in kronor per month or None, invoice quota per month or None)
KONTROLL_TIERS = (
    ("Kontroll 100", 990, 100),
    ("Kontroll 300", 1_990, 300),
    ("Kontroll 750", 3_990, 750),
    ("Kontroll 1500", 6_990, 1500),
    ("Enterprise", None, None),
)
TIER_ORG = "demo-programvara"
PACKAGE_ORG = "demo-partner"
EXTRA_PACKAGE = "Produktsponsor"

_NEXT_NUMBER = (
    "insert into quote_number_sequences (organization_id, year, last_value)"
    " values (%s, %s, 1) on conflict (organization_id, year)"
    " do update set last_value = quote_number_sequences.last_value + 1 returning last_value"
)


async def _tiers(ctx: SeedContext, org_id: UUID) -> list[UUID]:
    for position, (name, kronor, quota) in enumerate(KONTROLL_TIERS, start=1):
        await ctx.conn.execute(
            "insert into quote_tiers (organization_id, name, default_amount_minor,"
            " billing_period, invoice_quota_per_month, binding_months, position)"
            " select %s, %s, %s, 'monthly', %s, %s, %s where not exists (select 1"
            " from quote_tiers where organization_id = %s and lower(name) = lower(%s)"
            " and deleted_at is null)",
            (
                org_id,
                name,
                kronor * 100 if kronor is not None else None,
                quota,
                12,
                position,
                org_id,
                name,
            ),
        )
    cur = await ctx.conn.execute(
        "select id from quote_tiers where organization_id = %s and deleted_at is null"
        " order by position",
        (org_id,),
    )
    return [row["id"] for row in await cur.fetchall()]


async def _extra_package(ctx: SeedContext, org_id: UUID) -> None:
    await ctx.conn.execute(
        "insert into sponsorship_packages (organization_id, name, position)"
        " select %s, %s, (select coalesce(max(position), 0) + 1 from sponsorship_packages"
        " where organization_id = %s) where not exists (select 1 from sponsorship_packages"
        " where organization_id = %s and lower(name) = lower(%s) and deleted_at is null)",
        (org_id, EXTRA_PACKAGE, org_id, org_id, EXTRA_PACKAGE),
    )


async def _deals(ctx: SeedContext, org_id: UUID, *, sent: bool, limit: int) -> list[dict]:
    cur = await ctx.conn.execute(
        "select d.id, d.name, d.company_id, d.primary_contact_id, d.owner_user_id,"
        " d.amount_minor, d.currency, d.amount_interval, d.sponsorship_package_id,"
        " p.kind from deals d"
        " join pipeline_stages s on s.id = d.stage_id and s.organization_id = d.organization_id"
        " join pipelines p on p.id = d.pipeline_id and p.organization_id = d.organization_id"
        " where d.organization_id = %s and d.deleted_at is null and d.company_id is not null"
        " and s.category = 'open' and (s.key in ('quote_sent', 'proposal_sent')) = %s"
        " and not exists (select 1 from quotes q where q.organization_id = d.organization_id"
        " and q.deal_id = d.id) order by d.id limit %s",
        (org_id, sent, limit),
    )
    return [dict(row) for row in await cur.fetchall()]


async def run(ctx: SeedContext) -> None:
    for key, org_id in sorted(ctx.ids["organization"].items()):
        rng = random.Random(f"{ctx.seed}:quotes:{key}")  # noqa: S311 - fictional data
        await ctx.set_org(org_id)
        tiers = await _tiers(ctx, org_id) if key == TIER_ORG else []
        if key == PACKAGE_ORG:
            await _extra_package(ctx, org_id)
        year = ctx.base_date.year
        for sent in (True, False):
            for deal in await _deals(ctx, org_id, sent=sent, limit=4 if sent else 2):
                cur = await ctx.conn.execute(_NEXT_NUMBER, (org_id, year))
                row = await cur.fetchone()
                assert row is not None  # noqa: S101
                sent_at = ctx.base_date - timedelta(days=rng.randint(2, 40)) if sent else None
                tier = rng.choice(tiers) if tiers and deal["kind"] == "sales" else None
                package = deal["sponsorship_package_id"] if deal["kind"] == "sponsorship" else None
                await ctx.conn.execute(
                    "insert into quotes (organization_id, deal_id, company_id,"
                    " contact_person_id, quote_number, title, status, tier_id,"
                    " sponsorship_package_id, amount_minor, currency, billing_period,"
                    " value_description, binding_months, valid_until, sent_at, owner_user_id)"
                    " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,"
                    " %s)",
                    (
                        org_id,
                        deal["id"],
                        deal["company_id"],
                        deal["primary_contact_id"],
                        f"OFF-{year}-{row['last_value']:04d}",
                        default_title(deal["name"]),
                        "sent" if sent else "draft",
                        tier,
                        package,
                        deal["amount_minor"],
                        deal["currency"],
                        deal["amount_interval"],
                        "Logga på tävlingsbilen och 20 % rabatt på reservdelar"
                        if package
                        else None,
                        12 if tier else None,
                        (ctx.base_date + timedelta(days=rng.randint(-5, 30))).date(),
                        sent_at,
                        deal["owner_user_id"],
                    ),
                )


SEEDER = Seeder("quotes", ("deals", "sponsorship"), run)
