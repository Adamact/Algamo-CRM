"""The quote's PDF (#122): upload with versions, download, "Ta bort"/"Återställ", the
draft with the PDF attached, GDPR erasure and the file sweep. Every PDF is generated here
(R2): a `%PDF-` header and random bytes, fictional names only."""

import asyncio
import json
import os
import secrets
import time
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote as pct

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI

from crm.attachments import service as attachments
from crm.core.config import Settings, get_settings
from crm.gdpr import erasure
from crm.gdpr.registry import registered
from crm.mail.fake_provider import FakeMailProvider
from crm.mail.graph.client import GraphError
from crm.mail.registry import register_mail_provider, registered_providers
from crm.main import create_app
from crm.security.csrf import CSRF_HEADER
from crm.security.keyring import Keyring
from crm.security.reencrypt import reencrypt_all
from integration.conftest import AppConnection, HarnessDatabase
from integration.follow_ups.test_drafts import _connect
from integration.kunder.test_quote_workflow import audit, person
from integration.kunder.test_quotes import (  # noqa: F401 - `world` is a fixture
    World,
    deal,
    err,
    new_quote,
    ok,
    url,
    world,
)
from integration.tenancy import in_context, sign_in
from integration.test_gdpr import files as extract_files
from integration.test_members import Org, as_user

pytestmark = pytest.mark.integration

NAME = "Offert Åkeri AB \N{EN DASH} version 2.pdf"


def stored_files(root: Path) -> list[Path]:
    return [p for p in root.rglob("*") if p.is_file()]


def pdf(size: int = 2000) -> bytes:
    """A fictional PDF: the magic bytes, then random content."""
    head = b"%PDF-1.7\n"
    return head + secrets.token_bytes(max(size - len(head), 1))


@pytest.fixture(autouse=True)
def _files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    root = tmp_path / "files"
    monkeypatch.setenv("CRM_FILES_DIR", str(root))
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEYS", Fernet.generate_key().decode())
    monkeypatch.setenv("GDPR_SUPPRESSION_KEY", "fiktiv-nyckel-" + "x" * 40)
    get_settings.cache_clear()
    yield root
    get_settings.cache_clear()


async def upload(
    client: httpx.AsyncClient, org: Org, quote_id: str, content: bytes, name: str = NAME
) -> httpx.Response:
    return await client.post(
        url(org, f"quotes/{quote_id}/attachments?file_name={pct(name)}"),
        content=content,
        headers={"Content-Type": "application/pdf"},
    )


async def quote_for(client: httpx.AsyncClient, org: Org, **values: Any) -> dict[str, Any]:
    current = await deal(client, org)
    return dict(await new_quote(client, org, current["id"], **values))


async def test_upload_versions_download_and_trash(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    world: World,  # noqa: F811
    _files: Path,
) -> None:
    await as_user(app_conn, client, world.a.member)
    quote = await quote_for(client, world.a)
    first = pdf()

    created = await upload(client, world.a, quote["id"], first)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["created"] is True
    [v1] = body["attachments"]
    assert (v1["version"], v1["file_name"], v1["is_current"]) == (1, NAME, True)
    assert v1["size_bytes"] == len(first)

    # Encrypted on disk, under the organization and the quote, outside any web root.
    [stored] = stored_files(_files)
    assert stored.relative_to(_files).parts[:3] == (str(world.a.id), "quotes", quote["id"])
    raw = stored.read_bytes()
    assert not raw.startswith(b"%PDF-") and first not in raw

    # The same file again: nothing new ("Filen är redan uppladdad").
    again = await upload(client, world.a, quote["id"], first)
    assert again.status_code == 200 and again.json()["created"] is False
    assert len(again.json()["attachments"]) == 1

    second = pdf(3000)
    [v2, old] = (await ok(await upload(client, world.a, quote["id"], second)))["attachments"]
    assert (v2["version"], v2["is_current"], old["version"], old["is_current"]) == (
        2,
        True,
        1,
        False,
    )

    # Both versions download, with å/ä/ö kept in filename* (RFC 5987) and no caching.
    for version, content in ((v2, second), (old, first)):
        response = await client.get(version["download_url"])
        assert response.status_code == 200
        assert response.content == content
        assert response.headers["content-type"] == "application/pdf"
        assert response.headers["cache-control"] == "no-store"
        disposition = response.headers["content-disposition"]
        assert disposition.startswith("attachment; ")
        assert f"filename*=UTF-8''{pct(NAME, safe='')}" in disposition

    # Not a PDF, or too large: the one Swedish message ("Endast PDF-filer upp till 10 MB").
    for bad in (b"PK\x03\x04 inte en pdf", b"", pdf(attachments.MAX_BYTES + 1)):
        response = await upload(client, world.a, quote["id"], bad)
        assert response.status_code in (413, 422)
        assert err(response)["code"] == "attachment_invalid"

    # "Ta bort" the current version: version 1 is current again; "Visa borttagna" shows it.
    deleted = await client.delete(v2["download_url"])
    assert deleted.status_code == 204
    listing = await ok(await client.get(url(world.a, f"quotes/{quote['id']}/attachments")))
    assert [(a["version"], a["is_current"]) for a in listing["attachments"]] == [(1, True)]
    assert (await client.get(v2["download_url"])).status_code == 404
    with_deleted = await ok(
        await client.get(url(world.a, f"quotes/{quote['id']}/attachments?include_deleted=true"))
    )
    assert [(a["version"], a["deleted_at"] is not None) for a in with_deleted["attachments"]] == [
        (2, True),
        (1, False),
    ]
    restored = await ok(await client.post(f"{v2['download_url']}/restore"))
    assert [a["version"] for a in restored["attachments"] if a["deleted_at"] is None] == [2, 1]

    # A new upload after a deletion still counts up: never a second version 2.
    await ok(await client.delete(v2["download_url"]))
    third = (await ok(await upload(client, world.a, quote["id"], pdf(1500))))["attachments"]
    assert [a["version"] for a in third] == [3, 1]

    # Timeline and audit: uploads, deletions and the restore.
    timeline = await ok(await client.get(url(world.a, f"timeline/quote/{quote['id']}")))
    keys = sorted(
        (i["payload"]["message_key"], i["payload"]["params"].get("version"))
        for i in timeline["items"]
        if i["kind"] == "child"
    )
    assert keys == sorted(
        [
            ("kunder.child.quotePdfUploaded", 1),
            ("kunder.child.quotePdfUploaded", 2),
            ("kunder.child.quotePdfUploaded", 3),
            ("kunder.child.quotePdfDeleted", 2),
            ("kunder.child.quotePdfDeleted", 2),
            ("kunder.child.quotePdfRestored", 2),
        ]
    )
    uploads = await audit(owner_conn, world.a, "attachment.uploaded")
    assert [e["metadata"]["version"] for e in uploads] == [1, 2, 3]
    assert all("file_name" not in e["metadata"] for e in uploads)
    assert len(await audit(owner_conn, world.a, "attachment.deleted")) == 2
    assert len(await audit(owner_conn, world.a, "attachment.restored")) == 1


async def test_a_damaged_or_missing_file_is_gone_not_an_error(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    world: World,  # noqa: F811
    _files: Path,
) -> None:
    await as_user(app_conn, client, world.a.member)
    quote = await quote_for(client, world.a)
    [v1] = (await ok(await upload(client, world.a, quote["id"], pdf())))["attachments"]
    [stored] = stored_files(_files)
    stored.write_bytes(stored.read_bytes()[:-8] + b"skadad!!")
    damaged = await client.get(v1["download_url"])
    assert (damaged.status_code, err(damaged)["code"]) == (410, "attachment_missing")
    stored.unlink()
    missing = await client.get(v1["download_url"])
    assert (missing.status_code, err(missing)["code"]) == (410, "attachment_missing")


async def test_readers_and_other_organizations_get_nothing(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    world: World,  # noqa: F811
) -> None:
    await as_user(app_conn, client, world.a.member)
    quote = await quote_for(client, world.a)
    [v1] = (await ok(await upload(client, world.a, quote["id"], pdf())))["attachments"]

    await as_user(app_conn, client, world.a.reader)
    assert (await client.get(v1["download_url"])).status_code == 200
    assert (await upload(client, world.a, quote["id"], pdf())).status_code == 403
    assert (await client.delete(v1["download_url"])).status_code == 403

    # Organization B's member, in B, with A's ids: 404 for download, delete, restore, list.
    await as_user(app_conn, client, world.b.member)
    foreign = f"/api/o/{world.b.slug}/attachments/{v1['id']}"
    assert (await client.get(foreign)).status_code == 404
    assert (await client.delete(foreign)).status_code == 404
    assert (await client.post(f"{foreign}/restore")).status_code == 404
    listing = await client.get(url(world.b, f"quotes/{quote['id']}/attachments"))
    assert listing.status_code == 404
    assert (await upload(client, world.b, quote["id"], pdf())).status_code == 404


async def test_two_uploads_at_once_get_two_versions(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    world: World,  # noqa: F811
) -> None:
    await as_user(app_conn, client, world.a.member)
    quote = await quote_for(client, world.a)
    responses = await asyncio.gather(
        upload(client, world.a, quote["id"], pdf()),
        upload(client, world.a, quote["id"], pdf()),
    )
    assert sorted(r.status_code for r in responses) == [201, 201]
    listing = await ok(await client.get(url(world.a, f"quotes/{quote['id']}/attachments")))
    assert sorted(a["version"] for a in listing["attachments"]) == [1, 2]


def test_file_names_are_cleaned() -> None:
    clean = attachments.clean_file_name
    assert clean("C:\\Users\\x\\Offert Åkeri.pdf") == "Offert Åkeri.pdf"
    assert clean("../../etc/passwd") == "passwd.pdf"
    assert clean("A\u0308ngsbacka\x00\x1f\u202e.pdf") == "Ängsbacka.pdf"
    assert clean("   ") == attachments.DEFAULT_FILE_NAME
    assert clean(None) == attachments.DEFAULT_FILE_NAME
    long = clean("x" * 400 + ".pdf")
    assert len(long) == 255 and long.endswith(".pdf")


# --- "Förbered e-post med offert" -----------------------------------------------------------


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


async def test_the_draft_carries_the_current_pdf_and_a_failure_leaves_no_draft(
    mailbox_app: tuple[FastAPI, FakeMailProvider],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    world: World,  # noqa: F811
) -> None:
    app, provider = mailbox_app
    await _connect(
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
        contact = await person(owner_conn, world.a, "Åsa", "asa.pdf@example.com")
        quote = await quote_for(client, world.a, contact_person_id=contact)
        await ok(await upload(client, world.a, quote["id"], pdf()))
        content = pdf(5 * 1024 * 1024)
        [current, _old] = (await ok(await upload(client, world.a, quote["id"], content)))[
            "attachments"
        ]

        answer = await ok(await client.post(url(world.a, f"quotes/{quote['id']}/draft")))
        assert answer["open_method"] == "outlook_web"
        assert answer["attachment"]["attached"] is True
        assert answer["attachment"]["version"] == 2
        [draft] = provider.drafts()
        [attached] = provider.attachments[draft.provider_message_id]
        assert (attached.name, attached.content_type) == (NAME, "application/pdf")
        assert attached.content == content

        timeline = await ok(await client.get(url(world.a, f"timeline/quote/{quote['id']}")))
        prepared = [
            i["payload"]
            for i in timeline["items"]
            if i["kind"] == "child" and "Draft" in i["payload"]["message_key"]
        ]
        assert [(p["message_key"], p["params"]["version"]) for p in prepared] == [
            ("kunder.child.quoteDraftPreparedWithPdf", 2)
        ]
        [entry] = await audit(owner_conn, world.a, "quote.draft_prepared")
        assert entry["metadata"]["attachment_version"] == 2

        # Attaching fails: the half-made draft is deleted, the member is told to try again.
        provider.fail_attachments = True
        failed = await client.post(url(world.a, f"quotes/{quote['id']}/draft"))
        assert (failed.status_code, err(failed)["code"]) == (502, "attachment_failed")
        assert len(provider.drafts()) == 1
        async with in_context(owner_conn, org_id=world.a.id):
            cur = await owner_conn.execute(
                "select status, status_reason from email_drafts where organization_id = %s"
                " and quote_id = %s order by created_at",
                (world.a.id, quote["id"]),
            )
            rows = [dict(r) for r in await cur.fetchall()]
        assert rows[-1] == {"status": "failed", "status_reason": "attachment_failed"}
        assert current["download_url"].endswith(answer["attachment"]["id"])


async def test_a_half_made_draft_that_could_not_be_deleted_is_removed_by_the_next_try(
    mailbox_app: tuple[FastAPI, FakeMailProvider],
    app_conn: AppConnection,
    owner_conn: AppConnection,
    world: World,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Attaching fails and so does deleting the half-made draft (the mailbox is briefly
    unreachable): the row is `unknown`, and the next "Förbered e-post med offert" removes
    that draft before it makes a new one, so no draft without its PDF stays in Utkast."""
    app, provider = mailbox_app
    await _connect(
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

    async def rows() -> list[dict[str, Any]]:
        async with in_context(owner_conn, org_id=world.a.id):
            cur = await owner_conn.execute(
                "select status, status_reason from email_drafts where organization_id = %s"
                " and quote_id = %s order by created_at",
                (world.a.id, quote["id"]),
            )
            return [dict(r) for r in await cur.fetchall()]

    async with client:
        await sign_in(app_conn, client, world.a.member)
        contact = await person(owner_conn, world.a, "Åsa", "asa.halv@example.com")
        quote = await quote_for(client, world.a, contact_person_id=contact)
        await ok(await upload(client, world.a, quote["id"], pdf()))

        delete_draft = provider.delete_draft

        async def unreachable(*_args: Any) -> None:
            raise GraphError(503, "ServiceUnavailable")

        provider.fail_attachments = True
        monkeypatch.setattr(provider, "delete_draft", unreachable)
        failed = await client.post(url(world.a, f"quotes/{quote['id']}/draft"))
        assert (failed.status_code, err(failed)["code"]) == (502, "attachment_failed")
        assert await rows() == [{"status": "unknown", "status_reason": "attachment_failed"}]
        [orphan] = provider.drafts()
        assert not provider.attachments.get(orphan.provider_message_id)
        # Not "förberedde e-post med offerten": nothing usable was prepared.
        timeline = await ok(await client.get(url(world.a, f"timeline/quote/{quote['id']}")))
        assert not [
            i
            for i in timeline["items"]
            if i["kind"] == "child" and "Draft" in i["payload"]["message_key"]
        ]

        # The mailbox answers again: the next try removes the half-made draft first.
        provider.fail_attachments = False
        monkeypatch.setattr(provider, "delete_draft", delete_draft)
        answer = await ok(await client.post(url(world.a, f"quotes/{quote['id']}/draft")))
        assert answer["attachment"]["attached"] is True
        [draft] = provider.drafts()
        assert draft.provider_message_id != orphan.provider_message_id
        assert len(provider.attachments[draft.provider_message_id]) == 1
        assert await rows() == [
            {"status": "failed", "status_reason": "attachment_failed"},
            {"status": "created", "status_reason": None},
        ]


async def test_without_a_mailbox_the_pdf_is_offered_for_download(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    world: World,  # noqa: F811
) -> None:
    await as_user(app_conn, client, world.a.member)
    contact = await person(owner_conn, world.a, "Åke", "ake.pdf@example.com")
    quote = await quote_for(client, world.a, contact_person_id=contact)
    [v1] = (await ok(await upload(client, world.a, quote["id"], pdf())))["attachments"]
    answer = await ok(await client.post(url(world.a, f"quotes/{quote['id']}/draft"), json={}))
    assert answer["open_method"] in ("mailto", "eml")
    assert answer["attachment"] == {
        "id": v1["id"],
        "file_name": NAME,
        "version": 1,
        "download_url": v1["download_url"],
        "attached": False,
    }


# --- GDPR erasure, the sweep and key rotation --------------------------------------------------


async def test_erasing_the_contact_deletes_the_pdfs_and_the_sweep_their_files(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    world: World,  # noqa: F811
    _files: Path,
) -> None:
    await as_user(app_conn, client, world.a.member)
    contact = await person(owner_conn, world.a, "Åsa", "asa.radera@example.com")
    quote = await quote_for(client, world.a, contact_person_id=contact)
    other = await quote_for(client, world.a)
    await ok(await upload(client, world.a, quote["id"], pdf()))
    [gone] = (await ok(await upload(client, world.a, quote["id"], pdf())))["attachments"][:1]
    await ok(await client.delete(gone["download_url"]))
    [kept] = (await ok(await upload(client, world.a, other["id"], pdf())))["attachments"]

    settings: Settings = get_settings()
    async with in_context(app_conn, org_id=world.a.id, user_id=world.a.admin):
        result = await erasure.erase(
            app_conn,
            settings,
            world.a.id,
            uuid.UUID(contact),
            reason="subject_request",
            note=None,
            actor_user_id=world.a.admin,
        )
    # Both versions, the deleted one too.
    assert result.counts["files"] == 2
    async with in_context(owner_conn, org_id=world.a.id):
        cur = await owner_conn.execute(
            "select target_id from attachments where organization_id = %s", (world.a.id,)
        )
        assert [str(r["target_id"]) for r in await cur.fetchall()] == [other["id"]]
    assert len(stored_files(_files)) == 3

    # The sweep: files older than the grace period without a row go; the rest stay.
    store = attachments.file_store(settings)
    stale = time.time() - attachments.ORPHAN_GRACE_SECONDS - 60
    for path in stored_files(_files):
        os.utime(path, (stale, stale))
    temp = _files / str(world.a.id) / "quotes" / other["id"] / ".tmp-halvfardig"
    temp.write_bytes(b"x")
    os.utime(temp, (stale, stale))
    fresh_orphan = f"{world.a.id}/quotes/{other['id']}/{uuid.uuid4()}.pdf.enc"
    store.write(fresh_orphan, b"ny")
    swept = await attachments.sweep_files(world.db, settings)
    assert swept.deleted == 3
    remaining = sorted(p.name for p in stored_files(_files))
    assert remaining == sorted([f"{kept['id']}.pdf.enc", fresh_orphan.rsplit("/", 1)[-1]])
    assert (await client.get(kept["download_url"])).status_code == 200


async def test_the_register_extract_names_the_pdfs_of_the_contacts_quotes(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    owner_conn: AppConnection,
    world: World,  # noqa: F811
) -> None:
    """Erasure treats a quote's PDFs as its contact person's data, so the extract (#115)
    lists them: every version by name under its quote, the file itself not included."""
    assert registered("attachments")
    await as_user(app_conn, client, world.a.member)
    contact = await person(owner_conn, world.a, "Åsa", "asa.utdrag@example.com")
    quote = await quote_for(client, world.a, contact_person_id=contact)
    other = await quote_for(client, world.a)
    content = pdf()
    await ok(await upload(client, world.a, quote["id"], content))
    [gone, _v1] = (await ok(await upload(client, world.a, quote["id"], pdf())))["attachments"]
    await ok(await client.delete(gone["download_url"]))
    await ok(await upload(client, world.a, other["id"], pdf(), name="Annan kund.pdf"))

    await as_user(app_conn, client, world.a.admin)
    response = await client.post(f"/api/o/{world.a.slug}/gdpr/export", json={"contact_id": contact})
    out = extract_files(response)
    [listed] = out["relationer.json"]["quotes"]
    assert listed["id"] == quote["id"]
    assert [
        (p["file_name"], p["version"], p["deleted_at"] is not None) for p in listed["pdfs"]
    ] == [
        (NAME, 1, False),
        (NAME, 2, True),
    ]
    assert all(set(p) == {"file_name", "version", "size_bytes", "created_at", "deleted_at"}
               for p in listed["pdfs"])  # fmt: skip
    assert "Annan kund" not in json.dumps(out["relationer.json"], ensure_ascii=False)
    assert content not in response.content


async def test_key_rotation_rewraps_the_file_keys(
    client: httpx.AsyncClient,
    app_conn: AppConnection,
    world: World,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await as_user(app_conn, client, world.a.member)
    quote = await quote_for(client, world.a)
    content = pdf()
    [v1] = (await ok(await upload(client, world.a, quote["id"], content)))["attachments"]
    old_keys = get_settings().fernet_keys
    new_key = Fernet.generate_key().decode()
    result = await reencrypt_all(world.db, Keyring([new_key, *old_keys]))
    assert result.columns["attachments.key_enc"].rotated >= 1
    # Only the new key left: the file, untouched on disk, still opens.
    monkeypatch.setenv("TOKEN_ENCRYPTION_KEYS", new_key)
    get_settings.cache_clear()
    settings = get_settings()
    async with in_context(app_conn, org_id=world.a.id):
        cur = await app_conn.execute("select * from attachments where id = %s", (v1["id"],))
        row = await cur.fetchone()
    assert row is not None
    assert await attachments.read_content(settings, dict(row)) == content
