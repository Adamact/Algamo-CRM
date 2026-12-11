"""Seeder `email_templates`: the fictional demo templates (#72, R2).

Demo Programvara AB (the Attestro-style seller) gets a first-contact template, which links
the organization's (fictional) privacy notice, set in orgs_and_members, with
{integritetslänk} (#112), and the
default follow-up; Demo Partnerförening gets a sponsor request in Swedish and in
English. No real people or companies; re-running without --reset changes nothing.
"""

from crm.mail.templates.variables import DASH
from crm.seed.runner import SeedContext, Seeder

ATTESTRO_FIRST = """Hej {kontakt.fornamn|där},

Jag heter {avsandare.fornamn} och arbetar på {organisation.namn}. Vi har byggt Attestro, \
som kontrollerar leverantörsfakturor mot avtal och prislistor innan de attesteras, så \
att felaktiga priser och dubbla fakturor fångas i tid.

Skulle det vara intressant för {foretag.namn|er}? Boka en kort demo så visar jag hur \
det fungerar på 20 minuter.

Vänliga hälsningar
{avsandare.namn}

Så behandlar vi personuppgifter: {integritetslänk}"""

FOLLOW_UP = """Hej {kontakt.fornamn|där},

Jag skrev till dig för några dagar sedan om Attestro och hur {foretag.namn|ni} kan \
fånga felaktiga leverantörsfakturor innan de attesteras.

Hinner du titta på en kort demo de närmaste veckorna?

Vänliga hälsningar
{avsandare.namn}"""

SPONSOR_SV = """Hej {kontakt.fornamn|där},

Jag hör av mig från {organisation.namn}. Vi söker sponsorer till vårt arbete under \
nästa år och tror att ett samarbete med {foretag.namn|er} skulle passa bra.

Har du möjlighet att ses en halvtimme och prata om hur ett sponsorskap kan se ut?

Vänliga hälsningar
{avsandare.namn}"""

SPONSOR_EN = """Hi {kontakt.fornamn|there},

I am reaching out from {organisation.namn}. We are looking for sponsors for next year \
and believe a partnership with {foretag.namn|your company} would be a great fit.

Would you have half an hour to talk about what a sponsorship could look like?

Best regards,
{avsandare.namn}"""

# (org key, stable key, name, purpose, language, is_default, subject, body)
TEMPLATES = (
    (
        "demo-programvara",
        "attestro-first",
        f"Attestro {DASH} första kontakt",
        "outreach",
        "sv",
        True,
        "Fånga felaktiga leverantörsfakturor, {foretag.namn|}",
        ATTESTRO_FIRST,
    ),
    (
        "demo-programvara",
        "attestro-follow-up",
        "Uppföljning efter första kontakt",
        "follow_up",
        "sv",
        True,
        "Uppföljning: Attestro",
        FOLLOW_UP,
    ),
    (
        "demo-partner",
        "sponsor-sv",
        "Sponsorförfrågan",
        "outreach",
        "sv",
        True,
        "Sponsorsamarbete med {organisation.namn}",
        SPONSOR_SV,
    ),
    (
        "demo-partner",
        "sponsor-en",
        "Sponsorship request",
        "outreach",
        "en",
        True,
        "Sponsorship with {organisation.namn}",
        SPONSOR_EN,
    ),
)


async def run(ctx: SeedContext) -> None:
    orgs = ctx.ids["organization"]
    for org_key, key, name, purpose, language, is_default, subject, body in TEMPLATES:
        org_id = orgs.get(org_key)
        if org_id is None:
            continue
        await ctx.set_org(org_id)
        await ctx.conn.execute(
            """
            insert into email_templates (id, organization_id, name, purpose, language,
                is_default, subject, body, created_at, updated_at)
            values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            on conflict (id) do nothing
            """,
            (
                ctx.stable_id("email_template", f"{org_key}:{key}"),
                org_id,
                name,
                purpose,
                language,
                is_default,
                subject,
                body,
                ctx.base_date,
                ctx.base_date,
            ),
        )


SEEDER = Seeder("email_templates", ("orgs_and_members",), run)
