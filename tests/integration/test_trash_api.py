"""The Papperskorg list: visibility per role, search, deleted-by and pagination (#21)."""

import uuid
from collections.abc import AsyncIterator

import httpx
import pytest

from crm.entities.trash import list_trash
from crm.tenant.tx import org_tx

from .conftest import AppConnection, HarnessDatabase
from .tenancy import add_member, create_org, create_user, in_context, sign_in
from .test_soft_delete import Pair, as_user, drop_pair, insert, make_pair, url
from .test_tenant_tx import make_ctx

pytestmark = pytest.mark.integration


@pytest.fixture
async def pair(
    owner_conn: AppConnection, app_conn: AppConnection, client: httpx.AsyncClient
) -> AsyncIterator[Pair]:
    parent, child = await make_pair(owner_conn)
    slug = f"org-{uuid.uuid4().hex[:10]}"
    org = await create_org(owner_conn, "Trash AB", slug)
    admin, member, other = [await create_user(owner_conn) for _ in range(3)]
    await add_member(owner_conn, org, admin, role="admin")
    await add_member(owner_conn, org, member, role="member")
    await add_member(owner_conn, org, other, role="member")
    await sign_in(app_conn, client, member)
    try:
        yield Pair(org, slug, parent, child, admin, member, other)
    finally:
        await drop_pair(owner_conn, parent, child)


async def delete_as(
    client: httpx.AsyncClient,
    app: AppConnection,
    pair: Pair,
    user: uuid.UUID,
    table: str,
    name: str,
) -> uuid.UUID:
    record = await insert(app, pair.org, table, name)
    await as_user(app, client, user)
    response = await client.post(url(pair, table, "delete"), json={"ids": [str(record)]})
    assert response.json() == {"deleted": 1}
    return record


async def test_members_see_their_own_deletions_and_admins_see_all(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, pair: Pair
) -> None:
    mine = await delete_as(client, app_conn, pair, pair.member, pair.parent, "Örebro Bygg AB")
    theirs = await delete_as(client, app_conn, pair, pair.other_member, pair.child, "Annan post")

    await as_user(app_conn, client, pair.member)
    member_view = (await client.get(f"/api/o/{pair.slug}/trash")).json()["items"]
    assert [item["id"] for item in member_view] == [str(mine)]
    # Asking for someone else's deletions changes nothing for a member.
    forced = await client.get(
        f"/api/o/{pair.slug}/trash", params={"deleted_by": str(pair.other_member)}
    )
    assert [item["id"] for item in forced.json()["items"]] == [str(mine)]

    await as_user(app_conn, client, pair.admin)
    admin_view = (await client.get(f"/api/o/{pair.slug}/trash")).json()["items"]
    assert [item["id"] for item in admin_view] == [str(theirs), str(mine)]
    item = admin_view[1]
    assert item["entity_type"] == pair.parent
    assert item["label_key"] == f"entities.{pair.parent}"
    assert item["name"] == "Örebro Bygg AB"
    assert item["deleted_by"]["id"] == str(pair.member)
    assert item["deleted_by"]["active"] is True
    by_other = await client.get(
        f"/api/o/{pair.slug}/trash", params={"deleted_by": str(pair.other_member)}
    )
    assert [i["id"] for i in by_other.json()["items"]] == [str(theirs)]
    by_type = await client.get(f"/api/o/{pair.slug}/trash", params={"types": [pair.child]})
    assert [i["id"] for i in by_type.json()["items"]] == [str(theirs)]


async def test_search_ignores_case_including_swedish_letters(
    client: httpx.AsyncClient, app_conn: AppConnection, pair: Pair
) -> None:
    await delete_as(client, app_conn, pair, pair.member, pair.parent, "Örebro Bygg AB")
    await delete_as(client, app_conn, pair, pair.member, pair.parent, "Åre Sport")

    for q, expected in (("örebro", ["Örebro Bygg AB"]), ("ÅRE", ["Åre Sport"]), ("100%", [])):
        response = await client.get(f"/api/o/{pair.slug}/trash", params={"q": q})
        assert [i["name"] for i in response.json()["items"]] == expected


async def test_deactivated_deleter_is_marked_inactive(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, pair: Pair
) -> None:
    await delete_as(client, app_conn, pair, pair.other_member, pair.parent, "Kvar efter Sara")
    async with in_context(owner_conn, org_id=pair.org):
        await owner_conn.execute(
            "update memberships set status = 'deactivated' where user_id = %s",
            (pair.other_member,),
        )

    await as_user(app_conn, client, pair.admin)
    [item] = (await client.get(f"/api/o/{pair.slug}/trash")).json()["items"]
    assert item["deleted_by"]["active"] is False


async def test_read_only_gets_403(
    client: httpx.AsyncClient, owner_conn: AppConnection, app_conn: AppConnection, pair: Pair
) -> None:
    reader = await create_user(owner_conn)
    await add_member(owner_conn, pair.org, reader, role="read_only")
    await as_user(app_conn, client, reader)

    assert (await client.get(f"/api/o/{pair.slug}/trash")).status_code == 403


async def test_restored_rows_leave_the_list(
    client: httpx.AsyncClient, app_conn: AppConnection, pair: Pair
) -> None:
    record = await delete_as(client, app_conn, pair, pair.member, pair.parent, "Tillbaka AB")

    await client.post(url(pair, pair.parent, "restore"), json={"ids": [str(record)]})

    assert (await client.get(f"/api/o/{pair.slug}/trash")).json()["items"] == []


async def test_cursor_pagination_newest_first(
    client: httpx.AsyncClient,
    owner_conn: AppConnection,
    app_conn: AppConnection,
    test_database: HarnessDatabase,
    pair: Pair,
) -> None:
    from crm.core.db import Database

    for n in range(5):
        await delete_as(client, app_conn, pair, pair.member, pair.parent, f"Post {n}")
    db = Database(test_database.app_url, max_size=1)
    await db.open()
    try:
        ctx = make_ctx(db, pair.org, pair.admin)
        seen: list[str] = []
        cursor = None
        pages = 0
        while True:
            async with org_tx(ctx) as conn:
                page = await list_trash(conn, ctx, cursor=cursor, limit=2)
            seen += [item["name"] for item in page["items"]]
            pages += 1
            cursor = page["next_cursor"]
            if cursor is None:
                break
    finally:
        await db.close()

    assert seen == [f"Post {n}" for n in reversed(range(5))]
    assert pages == 3


async def test_bad_cursor_is_a_validation_error(client: httpx.AsyncClient, pair: Pair) -> None:
    response = await client.get(f"/api/o/{pair.slug}/trash", params={"cursor": "inte-en-cursor"})

    assert response.status_code == 422
