"""Utskick (#144): the preview and its skip rules, the job that makes one Outlook draft per
contact in "CRM-utskick", throttling, reconnecting, crashes, caps and isolation. All
names and addresses are fictional (reserved domains)."""

import itertools
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI

from crm.core.config import Settings, get_settings
from crm.gdpr.email_hash import email_hash
from crm.mail.fake_provider import FakeMailProvider
from crm.mail.graph.client import GraphError
from crm.mail.provider import Address, DraftInput, ProviderContext
from crm.mail.registry import register_mail_provider, registered_providers
from crm.main import create_app
from crm.outreach.runner import Pace, run_batch
from crm.security.csrf import CSRF_HEADER
from integration.conftest import AppConnection, HarnessDatabase
from integration.follow_ups.test_drafts import _connect
from integration.kunder.test_quote_workflow import audit, person
from integration.kunder.test_quotes import (  # noqa: F401 - `world` is a fixture
    World,
    err,
    ok,
    url,
    world,
)
from integration.tenancy import in_context, sign_in
from integration.test_members import Org

pytestmark = pytest.mark.integration

SUBJECT = "Samarbete med {foretag.namn|er}, {kontakt.fornamn}?"
BODY = "Hej {kontakt.fornamn}!\n\nVi hörs.\n\n{avsandare.namn}"


class FakePace(Pace):
    """Time that moves only when the job waits: the waits are recorded."""

    def __init__(self) -> None:
        self.offset = 0.0
        self.waits: list[float] = []
        start = datetime.now(UTC)
        super().__init__(
            sleep=self._sleep,
            monotonic=lambda: self.offset,
            now=lambda: start + timedelta(seconds=self.offset),
        )

    async def _sleep(self, seconds: float) -> None:
        self.waits.append(seconds)
        self.offset += seconds


@pytest.fixture(autouse=True)
def _keys(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEYS", Fernet.generate_key().decode())
    monkeypatch.setenv("GDPR_SUPPRESSION_KEY", "fiktiv-nyckel-" + "x" * 40)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
async def mailbox_app(
    test_database: HarnessDatabase, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[tuple[FastAPI, FakeMailProvider]]:
    monkeypatch.setenv("DATABASE_URL", test_database.app_url)
    monkeypatch.setenv("MICROSOFT_CLIENT_ID", "00000000-1111-2222-3333-444444444444")
    monkeypatch.setenv("MICROSOFT_CLIENT_SECRET", "fiktiv-klienthemlighet")
    get_settings.cache_clear()
    provider = FakeMailProvider(messages=[])
    previous = registered_providers().get("microsoft")
    register_mail_provider("microsoft", lambda _settings: provider)  # type: ignore[arg-type,return-value]
    application = create_app()
    application.state.rate_limit_namespace = f"crm:test:{uuid.uuid4().hex}"
    try:
        async with application.router.lifespan_context(application):
            yield application, provider
    finally:
        if previous is not None:
            register_mail_provider("microsoft", previous)
        get_settings.cache_clear()


class Setup:
    def __init__(
        self,
        app: FastAPI,
        provider: FakeMailProvider,
        client: httpx.AsyncClient,
        world_: World,
        owner: AppConnection,
        mailbox: uuid.UUID,
    ) -> None:
        self.app = app
        self.provider = provider
        self.client = client
        self.world = world_
        self.owner = owner
        self.mailbox = mailbox
        self.org: Org = world_.a

    @property
    def settings(self) -> Settings:
        settings: Settings = self.app.state.settings
        return settings.model_copy(update={"outreach_pace_seconds": 1.0})

    async def contact(self, first: str, address: str | None = None, **flags: Any) -> str:
        found = await person(self.owner, self.org, first, address)
        if flags:
            async with in_context(self.owner, org_id=self.org.id):
                for column, value in flags.items():
                    await self.owner.execute(
                        f"update people set {column} = %s where id = %s",  # noqa: S608 - test
                        (value, found),
                    )
        return found

    async def suppress(self, address: str) -> None:
        async with in_context(self.owner, org_id=self.org.id):
            await self.owner.execute(
                "insert into marketing_suppressions (organization_id, email_hash, reason, source)"
                " values (%s, %s, 'unsubscribed', 'esp_unsubscribe')",
                (self.org.id, email_hash(self.settings, self.org.id, address)),
            )

    async def preview(self, ids: list[str], **body: Any) -> dict[str, Any]:
        payload = {"ids": ids, "subject": SUBJECT, "body": BODY, "name": "Grossister", **body}
        answer = await self.client.post(url(self.org, "outreach-batches"), json=payload)
        assert answer.status_code == 201, answer.text
        batch: dict[str, Any] = answer.json()["batch"]
        return batch

    async def start(self, batch: dict[str, Any]) -> dict[str, Any]:
        started = await ok(
            await self.client.post(url(self.org, f"outreach-batches/{batch['id']}/start"))
        )
        result: dict[str, Any] = started["batch"]
        return result

    async def run(self, batch: dict[str, Any], pace: Pace | None = None) -> str:
        return await run_batch(
            self.world.db, self.settings, self.org.id, uuid.UUID(batch["id"]), pace or FakePace()
        )

    async def detail(self, batch: dict[str, Any]) -> dict[str, Any]:
        got = await ok(await self.client.get(url(self.org, f"outreach-batches/{batch['id']}")))
        result: dict[str, Any] = got["batch"]
        return result


@pytest.fixture
async def setup(
    mailbox_app: tuple[FastAPI, FakeMailProvider],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    world: World,  # noqa: F811
) -> AsyncIterator[Setup]:
    app, provider = mailbox_app
    mailbox = await _connect(
        app_conn,
        app.state.settings,
        world.a.member,
        world.a.id,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        headers={**CSRF_HEADER, "Origin": app.state.settings.app_base_url},
    )
    async with client:
        await sign_in(app_conn, client, world.a.member)
        yield Setup(app, provider, client, world, owner_conn, mailbox)


def by_person(batch: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for item in batch["items"]:
        out.setdefault(item["person"]["id"], []).append(item)
    return out


async def test_ten_drafts_in_the_folder_and_five_left_out(setup: Setup) -> None:
    eligible = [await setup.contact(f"Kund{i}", f"kund{i}@example.com") for i in range(10)]
    no_email = await setup.contact("Utanadress")
    dnc = await setup.contact("Nej", "nej@example.com", do_not_contact=True)
    not_interested = await setup.contact(
        "Ointresse", "oint@example.com", outreach_status="not_interested"
    )
    suppressed = await setup.contact("Avreg", "avreg@example.com")
    await setup.suppress("avreg@example.com")
    ids = [*eligible, no_email, dnc, not_interested, suppressed, eligible[0]]

    checked = await ok(
        await setup.client.post(url(setup.org, "outreach-batches/recipients"), json={"ids": ids})
    )
    assert checked["max"] == 50
    assert [r["skip_reason"] for r in checked["recipients"]].count(None) == 10

    batch = await setup.preview(ids)
    assert batch["status"] == "preview"
    assert (batch["counts"]["included"], batch["counts"]["skipped"]) == (10, 5)
    reasons = [i["skip_reason"] for i in batch["items"] if i["status"] == "skipped"]
    assert reasons == [
        "no_email",
        "do_not_contact",
        "not_interested",
        "suppressed",
        "duplicate_in_batch",
    ]
    first = by_person(batch)[eligible[0]][0]
    assert first["subject"] == "Samarbete med er, Kund0?"
    assert first["body_text"].startswith("Hej Kund0!")

    started = await setup.start(batch)
    assert started["status"] == "queued"
    pace = FakePace()
    assert await setup.run(batch, pace) == "completed"

    folder = setup.provider.folders["CRM-utskick"]
    drafts = setup.provider.drafts()
    assert setup.provider.create_calls == 10
    assert {d.folder_id for d in drafts} == {folder}
    for index, draft in enumerate(sorted(drafts, key=lambda d: d.subject)):
        assert [a.address for a in draft.to] == [f"kund{index}@example.com"]
        assert draft.cc == ()
        assert draft.subject == f"Samarbete med er, Kund{index}?"
    # At least a second between two drafts in one mailbox.
    assert len([w for w in pace.waits if w >= 1.0]) == 9

    report = await setup.detail(batch)
    assert report["status"] == "completed"
    assert report["counts"]["created"] == 10
    created = [i for i in report["items"] if i["status"] == "created"]
    assert all(i["draft"]["url"].startswith("https://outlook.fake.test/") for i in created)
    async with in_context(setup.owner, org_id=setup.org.id):
        cur = await setup.owner.execute(
            "select count(*) as n from email_drafts where batch_id = %s", (batch["id"],)
        )
        row = await cur.fetchone()
    assert row is not None and row["n"] == 10
    [done] = await audit(setup.owner, setup.org, "outreach_batch.completed")
    assert done["metadata"]["created"] == 10

    # The contact's timeline names the batch.
    timeline = await ok(await setup.client.get(url(setup.org, f"timeline/person/{eligible[3]}")))
    [entry] = [i["payload"] for i in timeline["items"] if i["kind"] == "email"]
    assert entry["batch"] == {"id": batch["id"], "name": "Grossister"}


async def test_the_rules_run_again_before_each_draft(setup: Setup) -> None:
    keep = await setup.contact("Kvar", "kvar@example.com")
    later = await setup.contact("Senare", "senare@example.com")
    batch = await setup.preview([keep, later])
    await setup.start(batch)
    await setup.suppress("senare@example.com")

    assert await setup.run(batch) == "completed"
    items = by_person(await setup.detail(batch))
    assert items[keep][0]["status"] == "created"
    assert (items[later][0]["status"], items[later][0]["skip_reason"]) == ("skipped", "suppressed")
    assert setup.provider.create_calls == 1


async def test_reconnecting_and_retrying_makes_only_the_missing_drafts(setup: Setup) -> None:
    ids = [await setup.contact(f"Konto{i}", f"konto{i}@example.com") for i in range(3)]
    batch = await setup.preview(ids)
    await setup.start(batch)
    # The second draft: the token is refused, and refused again after refreshing.
    refused = GraphError(401, "InvalidAuthenticationToken")
    setup.provider.create_failures = [None, refused, refused]

    assert await setup.run(batch) == "completed_with_errors"
    report = await setup.detail(batch)
    assert [i["status"] for i in report["items"]] == ["created", "failed", "failed"]
    assert [i["error"] for i in report["items"]] == [None, "needs_reauth", "needs_reauth"]

    retried = await ok(
        await setup.client.post(url(setup.org, f"outreach-batches/{batch['id']}/retry-failed"))
    )
    assert retried["batch"]["status"] == "queued"
    assert await setup.run(batch) == "completed"
    assert len(setup.provider.drafts()) == 3
    assert [i["status"] for i in (await setup.detail(batch))["items"]] == ["created"] * 3


async def test_throttling_waits_retry_after_and_gives_up_after_five(setup: Setup) -> None:
    busy = await setup.contact("Strypt", "strypt@example.com")
    batch = await setup.preview([busy])
    await setup.start(batch)
    setup.provider.create_failures = [
        GraphError(429, "TooManyRequests", retry_after=2.0) for _ in range(5)
    ]
    pace = FakePace()

    assert await setup.run(batch, pace) == "completed_with_errors"
    [item] = (await setup.detail(batch))["items"]
    assert (item["status"], item["error"], item["attempts"]) == ("failed", "throttled", 5)
    # Between the five attempts four waits, each at least the Retry-After.
    throttled = [w for w in pace.waits if w >= 2.0]
    assert len(throttled) == 4
    assert all(later >= earlier for earlier, later in itertools.pairwise(throttled))
    assert setup.provider.create_calls == 5

    retry = url(setup.org, f"outreach-batches/{batch['id']}/retry-failed")
    await ok(await setup.client.post(retry))
    assert await setup.run(batch) == "completed"
    assert len(setup.provider.drafts()) == 1


async def test_a_crash_after_graph_made_the_draft_never_makes_a_second(setup: Setup) -> None:
    contact = await setup.contact("Krasch", "krasch@example.com")
    batch = await setup.preview([contact])
    await setup.start(batch)
    [item] = (await setup.detail(batch))["items"]
    # The previous worker made the draft in Outlook and died before storing anything.
    folder = await setup.provider.ensure_folder(ProviderContext("x", "x"), "CRM-utskick")
    await setup.provider.create_draft(
        ProviderContext("x", "x"),
        DraftInput(
            to=(Address("krasch@example.com"),),
            subject="Samarbete",
            body_html="<p>Hej</p>",
            body_text="Hej",
            correlation_id=item["draft_id"],
            folder_id=folder,
        ),
    )
    async with in_context(setup.owner, org_id=setup.org.id):
        await setup.owner.execute(
            "update outreach_batch_items set status = 'creating', attempts = 1 where id = %s",
            (item["id"],),
        )

    assert await setup.run(batch) == "completed"
    assert len(setup.provider.drafts()) == 1
    assert setup.provider.create_calls == 1


async def test_missing_values_block_the_start_until_written_or_excluded(setup: Setup) -> None:
    alone = await setup.contact("Ensam", "ensam@example.com")
    other = await setup.contact("Annan", "annan@example.com")
    batch = await setup.preview([alone, other], subject="Om {foretag.namn}", body=BODY)
    assert {i["skip_reason"] for i in batch["items"]} == {"missing_variable"}
    assert batch["items"][0]["missing"] == ["foretag.namn"]

    refused = await setup.client.post(url(setup.org, f"outreach-batches/{batch['id']}/start"))
    assert (refused.status_code, err(refused)["code"]) == (409, "batch_incomplete")

    first, second = batch["items"]
    edited = await ok(
        await setup.client.patch(
            url(setup.org, f"outreach-batches/{batch['id']}/items/{first['id']}"),
            json={"subject_override": "Om ert företag"},
        )
    )
    assert (edited["item"]["subject"], edited["item"]["skip_reason"]) == ("Om ert företag", None)
    excluded = await ok(
        await setup.client.patch(
            url(setup.org, f"outreach-batches/{batch['id']}/items/{second['id']}"),
            json={"excluded": True},
        )
    )
    assert excluded["item"]["skip_reason"] == "excluded_by_user"
    assert excluded["counts"]["included"] == 1

    await setup.start(batch)
    assert await setup.run(batch) == "completed"
    [draft] = setup.provider.drafts()
    assert draft.subject == "Om ert företag"
    entries = await audit(setup.owner, setup.org, "outreach_batch.item_updated")
    assert {e["metadata"]["subject_overridden"] for e in entries} == {True, False}


async def test_caps_ownership_and_other_organizations(
    setup: Setup, app_conn: AppConnection
) -> None:
    ids = [await setup.contact(f"Tak{i}", f"tak{i}@example.com") for i in range(4)]
    async with in_context(setup.owner, org_id=setup.org.id):
        await setup.owner.execute(
            "update organizations set settings = settings || %s::jsonb where id = %s",
            ('{"outreach": {"batch_max_size": 3, "batch_daily_draft_cap": 2}}', setup.org.id),
        )
    too_many = await setup.client.post(
        url(setup.org, "outreach-batches"), json={"ids": ids, "subject": "Hej", "body": "Hej"}
    )
    assert (too_many.status_code, err(too_many)) == (
        422,
        {"code": "batch_too_large", "max": 3},
    )
    batch = await setup.preview(ids[:3])
    over = await setup.client.post(url(setup.org, f"outreach-batches/{batch['id']}/start"))
    assert (over.status_code, err(over)) == (
        409,
        {"code": "batch_daily_cap", "cap": 2, "used": 0},
    )

    # Another organization's contact does not exist here.
    foreign = await person(setup.owner, setup.world.b, "Främling", "framling@example.com")
    missing = await setup.client.post(
        url(setup.org, "outreach-batches"), json={"ids": [foreign], "subject": "Hej", "body": "Hej"}
    )
    assert missing.status_code == 404

    # Another member of A sees the batch but cannot start it; B's member does not see it.
    other = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=setup.app),
        base_url="http://test",
        headers={**CSRF_HEADER, "Origin": setup.settings.app_base_url},
    )
    async with other:
        await sign_in(app_conn, other, setup.org.admin)
        seen = await other.get(url(setup.org, f"outreach-batches/{batch['id']}"))
        assert seen.status_code == 200
        assert seen.json()["batch"]["is_mine"] is False
        refused = await other.post(url(setup.org, f"outreach-batches/{batch['id']}/cancel"))
        assert refused.status_code == 403
    outsider = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=setup.app),
        base_url="http://test",
        headers={**CSRF_HEADER, "Origin": setup.settings.app_base_url},
    )
    async with outsider:
        await sign_in(app_conn, outsider, setup.world.b.member)
        hidden = await outsider.get(url(setup.world.b, f"outreach-batches/{batch['id']}"))
        assert hidden.status_code == 404
        listed = await ok(await outsider.get(url(setup.world.b, "outreach-batches")))
        assert listed["batches"] == []


async def test_all_matching_a_filter_and_a_saved_view(setup: Setup) -> None:
    await setup.contact("Filtrerad", "filtrerad@example.com")
    await setup.contact("Annan", "annan@example.com")
    snapshot = {"search": "Filtrerad", "filters": []}
    checked = await ok(
        await setup.client.post(
            url(setup.org, "outreach-batches/recipients"), json={"filter_snapshot": snapshot}
        )
    )
    assert [r["person"]["name"] for r in checked["recipients"]] == ["Filtrerad Öberg"]

    view = await ok(
        await setup.client.post(
            url(setup.org, "views"),
            json={
                "object_type": "person",
                "name": "Alla kontakter",
                "visibility": "private",
                "config": {"version": 1, "search": "Annan", "filters": []},
            },
        )
    )
    batch = await setup.preview([], saved_view_id=view["view"]["id"])
    assert batch["source"] == "saved_view"
    assert [i["to"] for i in batch["items"]] == ["annan@example.com"]
