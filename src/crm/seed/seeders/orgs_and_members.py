"""Seeder `orgs_and_members`: three fictional organizations, ten users, eleven memberships.

- "Demo Programvara AB": 2 users, a SaaS seller with demo-led sales.
- "Exempel Bygg & Service AB": 1 user, a smaller organization.
- "Demo Partnerförening": 8 users, 2 of them former members (membership deactivated last
  season) for handover scenarios.
- Jörgen Älvström is an active member of both Demo Programvara AB and Demo Partnerförening:
  the case most likely to leak data between organizations.

Users, organizations and memberships are fixed (documented in docs/seeding.md for test
login); their ids derive from the seed. Re-running without --reset changes nothing.
"""

from dataclasses import dataclass
from datetime import timedelta

from psycopg.types.json import Jsonb

from crm.auth import passwords
from crm.fictional import email_for
from crm.seed.runner import SeedContext, SeededUser, Seeder
from crm.tenant.slug import validate_slug

# The privacy notice `{integritetslänk}` links to (#112), per organization key: a reserved
# domain (R2).
PRIVACY_NOTICES = {"demo-programvara": "https://demo-programvara.example/integritet"}


@dataclass(frozen=True)
class OrgSpec:
    key: str
    name: str
    kind: str
    domain: str
    accent_color: str


@dataclass(frozen=True)
class UserSpec:
    key: str
    first: str
    last: str
    domain: str


@dataclass(frozen=True)
class MemberSpec:
    org: str
    user: str
    role: str
    title: str | None = None
    # Days before the base date the membership ended; None = active.
    ended_days_ago: int | None = None


ORGS = (
    OrgSpec(
        "demo-programvara", "Demo Programvara AB", "company", "demo-programvara.example", "blue"
    ),
    OrgSpec(
        "exempel-bygg", "Exempel Bygg & Service AB", "company", "exempel-bygg.example", "amber"
    ),
    OrgSpec("demo-partner", "Demo Partnerförening", "association", "demo-partner.test", "green"),
)

USERS = (
    UserSpec("asa", "Åsa", "Öhman", "demo-programvara.example"),
    UserSpec("jorgen", "Jörgen", "Älvström", "demo-programvara.example"),
    UserSpec("marta", "Märta", "Ekström", "exempel-bygg.example"),
    UserSpec("bjorn", "Björn", "Sjöström", "demo-partner.test"),
    UserSpec("linnea", "Linnea", "Åberg", "demo-partner.test"),
    UserSpec("goran", "Göran", "Hägglund", "demo-partner.test"),
    UserSpec("karin", "Karin", "Söderberg", "demo-partner.test"),
    UserSpec("mans", "Måns", "Lövgren", "demo-partner.test"),
    UserSpec("sara", "Sara", "Nordström", "demo-partner.test"),
    UserSpec("orjan", "Örjan", "Bäckman", "demo-partner.test"),
)

MEMBERS = (
    MemberSpec("demo-programvara", "asa", "owner", "VD"),
    MemberSpec("demo-programvara", "jorgen", "admin", "Säljchef"),
    MemberSpec("exempel-bygg", "marta", "owner", "Ägare"),
    MemberSpec("demo-partner", "bjorn", "owner", "Ordförande"),
    MemberSpec("demo-partner", "linnea", "admin", "Kassör"),
    MemberSpec("demo-partner", "jorgen", "member", "Sponsoransvarig 2026"),
    MemberSpec("demo-partner", "goran", "member", "Eventansvarig"),
    MemberSpec("demo-partner", "karin", "member"),
    MemberSpec("demo-partner", "mans", "read_only"),
    # Former members: their membership ended after last season.
    MemberSpec("demo-partner", "sara", "member", "Sponsoransvarig 2025", ended_days_ago=150),
    MemberSpec("demo-partner", "orjan", "admin", "Kassör 2025", ended_days_ago=150),
)


async def run(ctx: SeedContext) -> None:
    conn = ctx.conn
    created = ctx.base_date - timedelta(days=365)

    for org in ORGS:
        validate_slug(org.key)
        # The history trigger writes the "created" event into this organization.
        await ctx.set_org(ctx.stable_id("organization", org.key))
        await conn.execute(
            """
            insert into organizations
                (id, name, slug, kind, accent_color, settings, created_at, updated_at)
            values (%s, %s, %s, %s, %s, %s, %s, %s)
            on conflict (id) do nothing
            """,
            (
                ctx.ids["organization"][org.key],
                org.name,
                org.key,
                org.kind,
                org.accent_color,
                Jsonb(
                    {"privacy": {"privacy_notice_url": PRIVACY_NOTICES[org.key]}}
                    if org.key in PRIVACY_NOTICES
                    else {}
                ),
                created,
                created,
            ),
        )

    home_org = {m.user: m.org for m in reversed(MEMBERS) if m.ended_days_ago is None}
    for user in USERS:
        email = email_for(user.first, user.last, user.domain)
        passwords.check_policy(ctx.password, email)
        user_id = ctx.stable_id("user", user.key)
        last_org = home_org.get(user.key)
        await conn.execute(
            """
            insert into users
                (id, email, display_name, password_hash, created_at, updated_at,
                 last_active_organization_id)
            values (%s, %s, %s, %s, %s, %s, %s)
            on conflict (id) do nothing
            """,
            (
                user_id,
                email,
                f"{user.first} {user.last}",
                passwords.hash_password(ctx.password),
                created,
                created,
                ctx.ids["organization"][last_org] if last_org else None,
            ),
        )

    by_key = {u.key: u for u in USERS}
    org_names = {o.key: o.name for o in ORGS}
    for org in ORGS:
        org_id = ctx.ids["organization"][org.key]
        await ctx.set_org(org_id)
        for index, member in enumerate(m for m in MEMBERS if m.org == org.key):
            joined = created + timedelta(days=7 * index)
            ended = member.ended_days_ago is not None
            ended_at = ctx.base_date - timedelta(days=member.ended_days_ago or 0)
            await conn.execute(
                """
                insert into memberships
                    (id, organization_id, user_id, role, status, title, joined_at,
                     deactivated_at, previous_role, created_at, updated_at)
                values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                on conflict (organization_id, user_id) do nothing
                """,
                (
                    ctx.stable_id("membership", f"{org.key}:{member.user}"),
                    org_id,
                    ctx.ids["user"][member.user],
                    member.role,
                    "deactivated" if ended else "active",
                    member.title,
                    joined,
                    ended_at if ended else None,
                    member.role if ended else None,
                    joined,
                    ended_at if ended else joined,
                ),
            )
            spec = by_key[member.user]
            ctx.users.append(
                SeededUser(
                    organization=org_names[org.key],
                    email=email_for(spec.first, spec.last, spec.domain),
                    display_name=f"{spec.first} {spec.last}",
                    role=member.role,
                    status="deactivated" if ended else "active",
                )
            )
    await ctx.set_org(None)


SEEDER = Seeder(name="orgs_and_members", depends_on=(), run=run)
