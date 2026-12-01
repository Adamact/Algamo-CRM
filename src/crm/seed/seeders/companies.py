"""Seeder `companies`: fictional companies in each dev organization (#34).

As many as the size profile says (`small`: 20). Names are clearly made up ("Demo
Norrgrossisten AB"), domains reserved (`.example`), phone numbers from PTS's series for
fiction, and organisationsnummer valid but starting with 4, a first digit no Swedish
organisation has (crm.fictional.orgnr). Cities with å/ä/ö exercise sorting and search.
Status, industry and lead source come from each organization's own options; owners are
its active members who can edit. Re-running without --reset changes nothing.
"""

import random

from crm.auth.permissions import permissions_for
from crm.domain.contact_fields import normalize_phone
from crm.domain.org_number import normalize_org_number
from crm.fictional.companies import company_domain, company_name
from crm.fictional.orgnr import fictional_valid_orgnr
from crm.fictional.phones import fiction_phone
from crm.seed.runner import SeedContext, Seeder

CITIES = (
    ("Malmö", "211 22"),
    ("Västerås", "722 11"),
    ("Umeå", "903 26"),
    ("Örebro", "702 10"),
    ("Göteborg", "411 03"),
    ("Linköping", "582 24"),
    ("Jönköping", "553 18"),
    ("Luleå", "972 31"),
    ("Arboga", "732 30"),
    ("Ängelholm", "262 31"),
)
STREETS = ("Storgatan", "Kungsgatan", "Järnvägsgatan", "Åsgränd", "Industrivägen", "Hamnvägen")


async def _options(ctx: SeedContext, field: str) -> list[str]:
    cur = await ctx.conn.execute(
        "select value from field_options"
        " where organization_id = current_setting('app.org_id')::uuid"
        " and object_type = 'company' and field_key = %s and is_active"
        " and deleted_at is null"
        " order by position",
        (field,),
    )
    return [row["value"] for row in await cur.fetchall()]


async def _owners(ctx: SeedContext) -> list:  # type: ignore[type-arg]
    cur = await ctx.conn.execute(
        "select user_id, role from memberships"
        " where organization_id = current_setting('app.org_id')::uuid and status = 'active'"
        " order by user_id"
    )
    return [
        r["user_id"] for r in await cur.fetchall() if "records.write" in permissions_for(r["role"])
    ]


async def run(ctx: SeedContext) -> None:
    for key, org_id in sorted(ctx.ids["organization"].items()):
        rng = random.Random(f"{ctx.seed}:companies:{key}")  # noqa: S311 - fictional data
        await ctx.set_org(org_id)
        statuses = await _options(ctx, "status")
        industries = await _options(ctx, "industry")
        sources = await _options(ctx, "lead_source")
        owners = await _owners(ctx)
        if not statuses:
            continue
        names: set[str] = set()
        for index in range(ctx.size.companies_per_org):
            name = company_name(rng)
            while name in names:
                name = company_name(rng)
            names.add(name)
            city, postal_code = rng.choice(CITIES)
            domain = company_domain(name)
            await ctx.conn.execute(
                """
                insert into companies (id, organization_id, name, org_number, domain,
                    website_url, industry, status, lead_source, phone, address_line1,
                    postal_code, city, owner_user_id, created_at, updated_at)
                values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                on conflict (id) do nothing
                """,
                (
                    ctx.stable_id("company", f"{key}:{index}"),
                    org_id,
                    name,
                    normalize_org_number(fictional_valid_orgnr(rng))
                    if rng.random() < 0.8
                    else None,
                    domain,
                    f"https://www.{domain}",
                    rng.choice(industries) if industries and rng.random() < 0.7 else None,
                    rng.choice(statuses),
                    rng.choice(sources) if sources and rng.random() < 0.6 else None,
                    normalize_phone(fiction_phone(rng)),
                    f"{rng.choice(STREETS)} {rng.randint(1, 120)}",
                    postal_code,
                    city,
                    rng.choice(owners) if owners else None,
                    ctx.base_date,
                    ctx.base_date,
                ),
            )


SEEDER = Seeder("companies", ("kunder_defaults",), run)
