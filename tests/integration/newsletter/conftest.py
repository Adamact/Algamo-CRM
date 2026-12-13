"""Fixtures for the newsletter consent tests (#138): two organizations with the sales
template (a "Kund" status, a won stage), a customer and a prospect company in each, and
helpers that create contacts and run the service in an organization's transaction as the
app role (row-level security applies). Fictional data only (R2)."""

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeVar

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from psycopg import sql

from crm.core.config import Settings, get_settings
from crm.core.db import Database
from crm.esp.fake import FakeEspClient
from crm.kunder.templates import seed_kunder_defaults
from crm.newsletter.eligibility import newsletter_audience_sql
from crm.tenant.tx import system_tx
from crm.worker.queue import job_arguments
from integration.conftest import AppConnection, HarnessDatabase
from integration.tenancy import in_context, sign_in
from integration.test_members import make_org

T = TypeVar("T")


@dataclass
class Side:
    id: uuid.UUID
    slug: str
    owner: uuid.UUID
    admin: uuid.UUID
    member: uuid.UUID
    reader: uuid.UUID
    customer: uuid.UUID
    prospect: uuid.UUID
    won_stage: uuid.UUID
    pipeline: uuid.UUID
    people: dict[str, uuid.UUID] = field(default_factory=dict)


@dataclass
class World:
    a: Side
    b: Side
    db: Database
    owner: AppConnection
    app: AppConnection
    settings: Settings

    async def person(
        self,
        side: Side,
        email: str | None,
        *,
        company: uuid.UUID | None = None,
        first_name: str = "Åsa",
        legal_basis: str = "legitimate_interest",
        do_not_contact: bool = False,
        outreach_status: str = "not_contacted",
    ) -> uuid.UUID:
        """A contact with `email` as primary address, created as the side's member."""
        async with in_context(self.owner, org_id=side.id, user_id=side.member):
            cur = await self.owner.execute(
                "insert into people (organization_id, first_name, last_name, outreach_status,"
                " company_id, legal_basis, do_not_contact) values (%s, %s, 'Testsson', %s, %s,"
                " %s, %s) returning id",
                (side.id, first_name, outreach_status, company, legal_basis, do_not_contact),
            )
            row = await cur.fetchone()
            assert row is not None
            if email:
                await self.owner.execute(
                    "insert into person_emails (organization_id, person_id, email, is_primary)"
                    " values (%s, %s, %s, true)",
                    (side.id, row["id"], email),
                )
        person_id: uuid.UUID = row["id"]
        side.people[first_name] = person_id
        return person_id

    @asynccontextmanager
    async def tx(self, side: Side, user: uuid.UUID | None = None) -> AsyncIterator[AppConnection]:
        """The side's transaction as crm_app: a member's, or the system's without a user."""
        async with in_context(self.app, org_id=side.id, user_id=user) as conn:
            yield conn

    async def run(
        self,
        side: Side,
        work: Callable[[AppConnection], Awaitable[T]],
        user: uuid.UUID | None = None,
    ) -> T:
        async with self.tx(side, user) as conn:
            return await work(conn)

    async def audience(self, side: Side) -> set[uuid.UUID]:
        async with self.tx(side) as conn:
            cur = await conn.execute(
                sql.SQL("select person_id, email from ({}) a").format(
                    newsletter_audience_sql(side.id)
                )
            )
            return {row["person_id"] for row in await cur.fetchall()}

    async def rows(self, side: Side, query: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
        async with in_context(self.owner, org_id=side.id):
            cur = await self.owner.execute(query.encode(), params)
            return [dict(row) for row in await cur.fetchall()]

    async def sign_in(self, client: httpx.AsyncClient, user: uuid.UUID) -> None:
        client.cookies.clear()
        await sign_in(self.app, client, user)


async def _one(conn: AppConnection, query: str, params: tuple[Any, ...]) -> uuid.UUID:
    cur = await conn.execute(query.encode(), params)
    row = await cur.fetchone()
    assert row is not None
    value: uuid.UUID = row["id"]
    return value


async def _side(owner: AppConnection, db: Database, name: str) -> Side:
    org = await make_org(owner, name)
    async with system_tx(db, org.id) as conn:
        await seed_kunder_defaults(conn, org.id, "sales_b2b")
    async with in_context(owner, org_id=org.id, user_id=org.admin):
        customer = await _one(
            owner,
            "insert into companies (organization_id, name, status) values (%s, %s, 'customer')"
            " returning id",
            (org.id, "Kundbolaget AB"),
        )
        prospect = await _one(
            owner,
            "insert into companies (organization_id, name, status) values (%s, %s, 'lead')"
            " returning id",
            (org.id, "Prospektbolaget AB"),
        )
        cur = await owner.execute(
            "select s.id, s.pipeline_id from pipeline_stages s where s.organization_id = %s"
            " and s.category = 'won' order by s.position limit 1",
            (org.id,),
        )
        won = await cur.fetchone()
        assert won is not None
    return Side(
        org.id,
        org.slug,
        org.owner,
        org.admin,
        org.member,
        org.reader,
        customer,
        prospect,
        won["id"],
        won["pipeline_id"],
    )


@pytest.fixture(autouse=True)
def journal_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "gdpr-journal"
    monkeypatch.setenv("GDPR_JOURNAL_DIR", str(directory))
    get_settings.cache_clear()
    return directory


@pytest.fixture
async def world(
    owner_conn: AppConnection,
    app_conn: AppConnection,
    test_database: HarnessDatabase,
    journal_dir: Path,
) -> AsyncIterator[World]:
    db = Database(test_database.app_url, max_size=2)
    await db.open()
    try:
        yield World(
            await _side(owner_conn, db, "Nyhetsbrev A AB"),
            await _side(owner_conn, db, "Nyhetsbrev B AB"),
            db,
            owner_conn,
            app_conn,
            get_settings(),
        )
    finally:
        await db.close()


def address(local: str) -> str:
    """A unique fictional address (R2)."""
    return f"{local}.{uuid.uuid4().hex[:8]}@exempel.test"


# --- the ESP (#141, #142) ---------------------------------------------------------------

DUMMY = "fiktiv-brevo-nyckel-a1b2"


class Esp:
    """One fake ESP account per organization; records the keys it was opened with."""

    def __init__(self) -> None:
        self.accounts: dict[str, FakeEspClient] = {}
        self.keys: list[str] = []

    def factory(self, provider: str, api_key: str) -> FakeEspClient:
        self.keys.append(api_key)
        return self.accounts.setdefault(api_key, FakeEspClient())

    def of(self, key: str = DUMMY) -> FakeEspClient:
        return self.accounts.setdefault(key, FakeEspClient())


class FakeQueue:
    """Records jobs after the real queue's checks (registered job, ids-only arguments)."""

    def __init__(self) -> None:
        self.jobs: list[dict[str, Any]] = []

    async def enqueue(
        self, job_name: str, *, org_id: Any = None, _job_id: str | None = None, **kwargs: Any
    ) -> str:
        arguments = job_arguments(job_name, org_id, kwargs)
        self.jobs.append({"job": job_name, "_job_id": _job_id, **arguments})
        return _job_id or job_name


@pytest.fixture
def esp_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEYS", Fernet.generate_key().decode())
    get_settings.cache_clear()


@pytest.fixture
def esp(app: FastAPI) -> Esp:
    fake = Esp()
    app.state.esp_factory = fake.factory
    app.state.queue = FakeQueue()
    return fake


@pytest.fixture
async def db(test_database: HarnessDatabase) -> AsyncIterator[Database]:
    """The ESP tests' pool: big enough for two syncs at once, each holding its lock and a
    transaction."""
    database = Database(test_database.app_url, max_size=6)
    await database.open()
    try:
        yield database
    finally:
        await database.close()


async def connect(
    world: World, client: httpx.AsyncClient, side: Side, key: str = DUMMY, **body: Any
) -> dict[str, Any]:
    await world.sign_in(client, side.admin)
    response = await client.put(
        f"/api/o/{side.slug}/settings/newsletter/esp",
        json={"api_key": key, "audience_list_name": "Nyhetsbrev", **body},
    )
    assert response.status_code == 200, response.text
    return response.json()


async def connection(world: World, side: Side) -> dict[str, Any]:
    (row,) = await world.rows(
        side, "select * from esp_connections where organization_id = %s", (side.id,)
    )
    return row
