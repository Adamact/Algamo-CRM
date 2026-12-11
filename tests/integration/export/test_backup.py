"""The organization backup (#64): every table as CSV in a streamed zip, trash included,
nothing from another organization and no secret ever. All data is fictional (R2)."""

import csv
import io
import json
import zipfile

import httpx
import pytest

from crm.export.registry import BACKUP_EXPORTERS, DENY
from integration.conftest import AppConnection
from integration.export.conftest import World, audit_rows, company
from integration.tenancy import in_context
from integration.test_members import as_user

pytestmark = pytest.mark.integration


def read_csv(archive: zipfile.ZipFile, name: str) -> list[dict[str, str]]:
    text = archive.read(name).decode("utf-8")
    assert text.startswith("\ufeff"), name
    return list(csv.DictReader(io.StringIO(text.lstrip("\ufeff")), delimiter=";"))


async def test_the_backup_holds_every_table_with_trash_and_nothing_else(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, world: World
) -> None:
    kept = await company(owner_conn, world.a, "Åkerbergs Gård AB", city="Skövde")
    async with in_context(owner_conn, org_id=world.a.id):
        await owner_conn.execute(
            "insert into custom_field_definitions (organization_id, object_type, key, label,"
            " type, position) values (%s, 'company', 'niva', 'Nivå', 'text', 1)",
            (world.a.id,),
        )
    binned = await company(
        owner_conn,
        world.a,
        "Papperskorgen AB",
        custom_fields='{"niva": "Guld"}',
        deleted_at="2026-12-01T10:00:00Z",
        deleted_by_user_id=world.a.owner,
    )
    theirs = await company(owner_conn, world.b, "Hemliga B AB", city="Visby")
    await as_user(app_conn, client, world.a.admin)
    session_cookie = next(iter(client.cookies.values()))

    response = await client.post(f"/api/o/{world.a.slug}/export/backup")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-accel-buffering"] == "no"
    assert f'filename="{world.a.slug}_backup_' in response.headers["content-disposition"]

    data = response.content
    archive = zipfile.ZipFile(io.BytesIO(data))
    assert archive.testzip() is None
    names = set(archive.namelist())
    assert {"README.txt", "manifest.json", "members.csv", "custom_fields.json"} <= names
    assert set(BACKUP_EXPORTERS) <= names

    manifest = json.loads(archive.read("manifest.json"))
    assert manifest["organization_id"] == str(world.a.id)
    assert manifest["schema_version"] == 1
    for name in BACKUP_EXPORTERS:
        rows = read_csv(archive, name)
        assert manifest["files"][name] == len(rows), name
        header = archive.read(name).decode("utf-8").lstrip("\ufeff").splitlines()[0]
        assert not DENY.search(header), (name, header)
        assert all(r.get("organization_id", str(world.a.id)) == str(world.a.id) for r in rows)

    companies = {r["id"]: r for r in read_csv(archive, "companies.csv")}
    assert set(companies) == {str(kept), str(binned)}
    assert companies[str(binned)]["deleted_at"].startswith("2026-12-01")
    assert companies[str(binned)]["cf_niva"] == "Guld"
    assert "merged_into_id" in companies[str(kept)]
    assert "custom_fields" not in companies[str(kept)]

    members = read_csv(archive, "members.csv")
    assert list(members[0]) == [
        "name",
        "email",
        "role",
        "title",
        "status",
        "joined_at",
        "access_until",
    ]
    assert sorted(m["role"] for m in members) == ["admin", "member", "owner", "read_only"]
    definitions = json.loads(archive.read("custom_fields.json"))["definitions"]
    assert [d["key"] for d in definitions] == ["niva"]

    # Nothing of organization B, and no session value, anywhere in the archive.
    everything = b"".join(archive.read(n) for n in names)
    assert str(theirs).encode() not in everything
    assert b"Hemliga B AB" not in everything
    assert str(world.b.id).encode() not in everything
    assert session_cookie.encode() not in everything
    assert b"password" not in everything.lower()

    [audit] = await audit_rows(owner_conn, world.a, "export.backup")
    assert audit["actor_user_id"] == world.a.admin
    assert audit["metadata"]["row_counts"]["companies.csv"] == 2


async def test_only_owners_and_admins_may_back_up(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    for user in (world.a.member, world.a.reader):
        await as_user(app_conn, client, user)
        response = await client.post(f"/api/o/{world.a.slug}/export/backup")
        assert response.status_code == 403


async def test_backups_are_rate_limited_per_organization(
    client: httpx.AsyncClient, app_conn: AppConnection, world: World
) -> None:
    await as_user(app_conn, client, world.a.owner)
    statuses = [
        (await client.post(f"/api/o/{world.a.slug}/export/backup")).status_code for _ in range(4)
    ]
    assert statuses == [200, 200, 200, 429]


async def test_no_export_writes_a_file(
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    world: World,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both exports are built in memory: every way to create a temporary file fails."""
    import tempfile

    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("an export tried to write a temporary file")

    for name in (
        "TemporaryFile",
        "NamedTemporaryFile",
        "SpooledTemporaryFile",
        "mkstemp",
        "mkdtemp",
    ):
        monkeypatch.setattr(tempfile, name, refuse)
    await company(owner_conn, world.a, "Minnet AB")
    await as_user(app_conn, client, world.a.owner)

    backup = await client.post(f"/api/o/{world.a.slug}/export/backup")
    assert backup.status_code == 200
    assert zipfile.ZipFile(io.BytesIO(backup.content)).testzip() is None
    for fmt in ("xlsx", "csv_excel"):
        view = await client.post(
            f"/api/o/{world.a.slug}/export/view",
            json={
                "entity_type": "company",
                "format": fmt,
                "columns": [{"name": "name", "header": "Namn"}],
                "title": "Företag",
            },
        )
        assert view.status_code == 200, view.text
