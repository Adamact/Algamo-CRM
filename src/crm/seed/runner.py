"""The seed runner behind `crm db-seed` (see docs/seeding.md).

Seeders are `Seeder(name, depends_on, run)` and run in dependency order inside one
transaction as the schema owner (MIGRATION_DATABASE_URL). The run ends with
`verify_cross_org()`; any mismatch rolls everything back.

Safety: `check_target()` refuses production (APP_ENV=production, or a database named like
PRODUCTION_DB_NAME) **before any connection is opened**.
"""

import time
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal

import psycopg
from faker import Faker
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import DictRow, dict_row

from crm.core.config import Settings
from crm.security.keyring import Keyring, KeyringError, keyring_from_settings
from crm.seed.verify import verify_cross_org

Size = Literal["small", "medium", "large"]
Connection = psycopg.AsyncConnection[DictRow]

# Fixed reference date: seeded dates are relative to it, never to "now".
BASE_DATE = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)
# Actor for history and audit rows written by seeders ("System (seed)" in the UI, #18).
SEED_ACTOR = "system:seed"
# Documented dev/test password for seeded users (docs/seeding.md); never used in staging.
DEV_SEED_PASSWORD = "fiktiv-demo-inloggning"  # noqa: S105
_NAMESPACE = uuid.UUID("5d0c8f0e-6a1b-4c35-9a52-2f1e0b7c4a11")


@dataclass(frozen=True)
class SizeProfile:
    """Volumes later seeders honour (companies and people per organization)."""

    name: Size
    companies_per_org: int
    people_per_org: int


SIZE_PROFILES: dict[Size, SizeProfile] = {
    "small": SizeProfile("small", companies_per_org=20, people_per_org=60),
    "medium": SizeProfile("medium", companies_per_org=300, people_per_org=1_200),
    "large": SizeProfile("large", companies_per_org=5_000, people_per_org=20_000),
}


class SeedRefused(Exception):
    """The target is production or the configuration is incomplete. Nothing was opened."""


class SeedError(Exception):
    """A seeder failed, the order has a cycle, or the cross-org check found mismatches."""


@dataclass(frozen=True)
class SeededUser:
    organization: str
    email: str
    display_name: str
    role: str
    status: str


@dataclass
class SeedContext:
    conn: Connection
    faker: Faker
    size: SizeProfile
    seed: int
    password: str
    base_date: datetime = BASE_DATE
    # Ids of earlier rows by kind and key, e.g. ids["organization"]["demo-partner"].
    ids: dict[str, dict[str, uuid.UUID]] = field(default_factory=dict)
    users: list[SeededUser] = field(default_factory=list)
    # Set only with MAIL_PROVIDER_MODE=fake and TOKEN_ENCRYPTION_KEYS (#346): the seeded
    # mailboxes then get encrypted fake tokens, so drafts work without "Anslut igen".
    mail_keyring: Keyring | None = None

    def stable_id(self, kind: str, key: str) -> uuid.UUID:
        """The same id for the same seed, kind and key on every run."""
        value = uuid.uuid5(_NAMESPACE, f"{self.seed}:{kind}:{key}")
        self.ids.setdefault(kind, {})[key] = value
        return value

    async def set_org(self, organization_id: uuid.UUID | None) -> None:
        """Act inside one organization: FORCE row-level security applies to the owner too.

        Also names the actor for the history trigger (#18): every seeded row is recorded
        as written by the system through the `seed` source.
        """
        await self.conn.execute(
            "select set_config('app.org_id', %s, true),"
            " set_config('app.actor_type', 'system', true),"
            " set_config('app.source', 'seed', true)",
            (str(organization_id) if organization_id else "",),
        )


@dataclass(frozen=True)
class Seeder:
    name: str
    depends_on: tuple[str, ...]
    run: Callable[[SeedContext], Awaitable[None]]


@dataclass(frozen=True)
class SeedResult:
    seconds: float
    seeders: list[str]
    users: list[SeededUser]


def order_seeders(seeders: Sequence[Seeder]) -> list[Seeder]:
    """Dependency order (stable for independent seeders). Raises SeedError on an unknown
    dependency or a cycle."""
    by_name = {s.name: s for s in seeders}
    for seeder in seeders:
        for dep in seeder.depends_on:
            if dep not in by_name:
                raise SeedError(f"seeder {seeder.name!r} depends on unknown {dep!r}")
    ordered: list[Seeder] = []
    done: set[str] = set()
    visiting: set[str] = set()

    def visit(seeder: Seeder, path: tuple[str, ...]) -> None:
        if seeder.name in done:
            return
        if seeder.name in visiting:
            raise SeedError("seeder dependency cycle: " + " -> ".join((*path, seeder.name)))
        visiting.add(seeder.name)
        for dep in seeder.depends_on:
            visit(by_name[dep], (*path, seeder.name))
        visiting.discard(seeder.name)
        done.add(seeder.name)
        ordered.append(seeder)

    for seeder in seeders:
        visit(seeder, ())
    return ordered


@dataclass(frozen=True)
class SeedTarget:
    conninfo: str
    password: str
    mail_keyring: Keyring | None = None


def fake_mail_keyring(settings: Settings) -> Keyring | None:
    """The keyring for the seeded mailboxes' fake tokens (#346): only with the fake mail
    provider and valid TOKEN_ENCRYPTION_KEYS, else None and the mailboxes get no tokens.
    Production never gets here (check_target refuses it, and so does the fake mode)."""
    if settings.mail_provider_mode != "fake":
        return None
    try:
        return keyring_from_settings(settings)
    except KeyringError:
        return None


def check_target(settings: Settings) -> SeedTarget:
    """Where to seed, or SeedRefused. Opens no connection."""
    if settings.app_env == "production":
        raise SeedRefused("refusing to seed: APP_ENV=production")
    url = settings.migration_database_url
    if url is None:
        raise SeedRefused("MIGRATION_DATABASE_URL is required (the seed runs as the owner)")
    conninfo = url.get_secret_value()
    try:
        dbname = conninfo_to_dict(conninfo).get("dbname")
    except psycopg.ProgrammingError:
        raise SeedRefused("MIGRATION_DATABASE_URL is not a valid connection string") from None
    if dbname == settings.production_db_name:
        raise SeedRefused(
            f"refusing to seed: the database is named like PRODUCTION_DB_NAME ({dbname!r})"
        )
    if settings.seed_user_password is not None:
        password = settings.seed_user_password.get_secret_value()
    elif settings.app_env in ("development", "test"):
        password = DEV_SEED_PASSWORD
    else:
        raise SeedRefused(f"SEED_USER_PASSWORD is required when APP_ENV={settings.app_env}")
    return SeedTarget(
        conninfo=conninfo, password=password, mail_keyring=fake_mail_keyring(settings)
    )


# Filled by migrations, not by seeders: emptying them would break the app until the
# database is migrated from scratch (without gdpr_erasable_tables, GDPR erasure refuses
# every table, #116).
KEEP_ON_RESET = ("schema_migrations", "gdpr_erasable_tables")


async def truncate_all(conn: Connection) -> None:
    """Empty every table except the migration-owned ones in KEEP_ON_RESET
    (development/test/staging only)."""
    cur = await conn.execute(
        """
        select table_name from information_schema.tables
        where table_schema = 'public' and table_type = 'BASE TABLE'
          and table_name <> all(%s)
        order by table_name
        """,
        (list(KEEP_ON_RESET),),
    )
    tables = [row["table_name"] for row in await cur.fetchall()]
    if tables:
        await conn.execute(
            sql.SQL("truncate {} restart identity cascade").format(
                sql.SQL(", ").join(sql.Identifier(t) for t in tables)
            )
        )


def default_seeders() -> list[Seeder]:
    from crm.seed.seeders import SEEDERS

    return list(SEEDERS)


async def run_seed(
    target: SeedTarget,
    *,
    seed: int = 42,
    size: Size = "small",
    reset: bool = False,
    seeders: Sequence[Seeder] | None = None,
) -> SeedResult:
    started = time.monotonic()
    ordered = order_seeders(default_seeders() if seeders is None else seeders)
    faker = Faker("sv_SE")
    faker.seed_instance(seed)
    async with await psycopg.AsyncConnection.connect(target.conninfo, row_factory=dict_row) as conn:
        ctx = SeedContext(
            conn=conn,
            faker=faker,
            size=SIZE_PROFILES[size],
            seed=seed,
            password=target.password,
            mail_keyring=target.mail_keyring,
        )
        async with conn.transaction():
            if reset:
                await truncate_all(conn)
            for seeder in ordered:
                await seeder.run(ctx)
            await ctx.set_org(None)
            mismatches = await verify_cross_org(conn)
            if mismatches:
                details = ", ".join(f"{name}: {count}" for name, count in mismatches.items())
                raise SeedError(f"cross-organization references found ({details})")
    return SeedResult(
        seconds=time.monotonic() - started,
        seeders=[s.name for s in ordered],
        users=ctx.users,
    )
