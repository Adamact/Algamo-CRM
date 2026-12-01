"""Seeder `kunder_defaults`: the Kunder template of each fictional organization (#35).

Demo Programvara AB sells demo-led (`sales_b2b`), Demo Partnerförening runs a sponsorship
pipeline (`sponsorship`) and Exempel Bygg & Service AB keeps it simple (`empty`). The
parts registered by the object issues (options, stages, packages) are seeded idempotently.
"""

from crm.kunder.templates import seed_kunder_defaults
from crm.seed.runner import SeedContext, Seeder

TEMPLATES = {
    "demo-programvara": "sales_b2b",
    "demo-partner": "sponsorship",
    "exempel-bygg": "empty",
}


async def run(ctx: SeedContext) -> None:
    for key, template in TEMPLATES.items():
        org_id = ctx.ids["organization"][key]
        await ctx.set_org(org_id)
        await seed_kunder_defaults(ctx.conn, org_id, template)


SEEDER = Seeder("kunder_defaults", ("orgs_and_members",), run)
