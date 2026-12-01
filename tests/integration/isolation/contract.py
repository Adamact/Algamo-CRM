"""Endpoint contract checks: an org endpoint called by A with B's ids must not reach B.

`check_cross_org()` and `check_role()` return problems as strings, so the negative
control can assert that a deliberately leaky endpoint is reported.
"""

import inspect
import json
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from psycopg import sql

from crm.core.db_tables import GLOBAL_TABLES
from crm.tenant.endpoints import NO_RECORD_INPUT, OrgEndpoint
from integration.conftest import AppConnection
from integration.tenancy import in_context

from .fixtures import IsolationFixtures, OrgSide
from .schema_checks import org_scoped_tables

NO_EFFECT = "no_effect"


async def snapshot(
    owner: AppConnection, org_id: uuid.UUID, *, skip: frozenset[str] = frozenset()
) -> dict[str, str]:
    """A digest per org-scoped table of the organization's rows, plus its organizations
    row. Filtered explicitly: some tables give the owner role a see-all policy."""
    tables = [
        t for t in await org_scoped_tables(owner, "public", set(GLOBAL_TABLES)) if t not in skip
    ]
    digests: dict[str, str] = {}
    async with in_context(owner, org_id=org_id):
        for table, column in [*((t, "organization_id") for t in tables), ("organizations", "id")]:
            cur = await owner.execute(
                sql.SQL(
                    "select count(*) as n,"
                    " md5(coalesce(string_agg(t::text, ',' order by t::text), '')) as digest"
                    " from {} t where {} = %s"
                ).format(sql.Identifier(table), sql.Identifier(column)),
                (org_id,),
            )
            row = await cur.fetchone()
            assert row is not None
            digests[table] = f"{row['n']}:{row['digest']}"
    return digests


def _diff(before: dict[str, str], after: dict[str, str]) -> list[str]:
    return sorted(t for t in before.keys() | after.keys() if before.get(t) != after.get(t))


async def call_spec(meta: OrgEndpoint, fixtures: IsolationFixtures) -> dict[str, Any]:
    builder = meta.isolation
    assert callable(builder)
    spec = builder(fixtures)
    if inspect.isawaitable(spec):
        spec = await spec
    if not isinstance(spec, dict) or not isinstance(spec.get("path", {}), dict):
        raise TypeError(
            f"{meta.method} {meta.path}: isolation fixture must return a dict with 'path'"
        )
    return spec


def _url(route_path: str, slug: str, path_params: dict[str, Any]) -> str:
    return route_path.format(org_slug=slug, **{k: str(v) for k, v in path_params.items()})


async def _request(
    client: httpx.AsyncClient, meta: OrgEndpoint, url: str, spec: dict[str, Any]
) -> httpx.Response:
    kwargs: dict[str, Any] = {"headers": {"origin": str(client.base_url).rstrip("/")}}
    if "params" in spec:  # query parameters naming B's records (e.g. ?ids=, #51)
        kwargs["params"] = spec["params"]
    if "json" in spec:
        kwargs["content"] = json.dumps(spec["json"])
        kwargs["headers"]["content-type"] = "application/json"
    return await client.request(meta.method, url, **kwargs)


async def check_cross_org(
    *,
    client: httpx.AsyncClient,
    owner: AppConnection,
    route_path: str,
    meta: OrgEndpoint,
    fixtures: IsolationFixtures,
) -> list[str]:
    """A's session, A's slug, B's records: 404 (403 for writes), or a declared 2xx no-op;
    B unchanged in every case and none of B's identifiers in the response."""
    label = f"{meta.method} {route_path}"
    spec = await call_spec(meta, fixtures)
    before = await snapshot(owner, fixtures.b.org_id)
    response = await _request(client, meta, _url(route_path, fixtures.a.slug, spec["path"]), spec)
    after = await snapshot(owner, fixtures.b.org_id)

    problems: list[str] = []
    allowed = {404} | ({403} if meta.kind == "write" else set())
    if spec.get("expect") == NO_EFFECT:
        if response.status_code >= 500:
            problems.append(f"{label}: {response.status_code} for another organization's ids")
    elif response.status_code not in allowed:
        problems.append(
            f"{label}: {response.status_code} for another organization's ids, expected "
            f"{' or '.join(map(str, sorted(allowed)))}"
        )
    changed = _diff(before, after)
    if changed:
        problems.append(f"{label}: changed organization B's data in {', '.join(changed)}")
    leaked = [value for value in _b_identifiers(fixtures.b, spec) if value in response.text]
    if leaked:
        problems.append(f"{label}: the response contains organization B's ids {sorted(leaked)}")
    return problems


def _b_identifiers(b: OrgSide, spec: dict[str, Any]) -> set[str]:
    # Ids the caller sent may be echoed in an error; B's own identifiers otherwise not.
    sent = {str(v) for v in spec.get("path", {}).values()} | {
        str(v) for v in _flatten(spec.get("json"))
    }
    return b.identifiers() - sent


def _flatten(value: Any) -> list[Any]:
    if isinstance(value, dict):
        return [x for v in value.values() for x in _flatten(v)]
    if isinstance(value, list):
        return [x for v in value for x in _flatten(v)]
    return [] if value is None else [value]


async def check_role(
    *,
    client: httpx.AsyncClient,
    owner: AppConnection,
    route_path: str,
    meta: OrgEndpoint,
    fixtures: IsolationFixtures,
) -> list[str]:
    """A read-only member of A calls an endpoint it lacks the permission for, on A's own
    records: 403 and no change to A's data (the audit log may record the attempt)."""
    label = f"{meta.method} {route_path}"
    own = fixtures.swapped()  # the fixture's "b" is now A
    spec = await call_spec(meta, own) if callable(meta.isolation) else {"path": {}}
    if meta.isolation == NO_RECORD_INPUT:
        spec = {"path": {}}
    before = await snapshot(owner, fixtures.a.org_id, skip=frozenset({"audit_log"}))
    response = await _request(client, meta, _url(route_path, fixtures.a.slug, spec["path"]), spec)
    after = await snapshot(owner, fixtures.a.org_id, skip=frozenset({"audit_log"}))
    problems = []
    if response.status_code != 403:
        problems.append(f"{label}: read_only got {response.status_code}, expected 403")
    changed = _diff(before, after)
    if changed:
        problems.append(f"{label}: read_only changed {', '.join(changed)}")
    return problems


ClientFactory = Callable[[uuid.UUID], Awaitable[httpx.AsyncClient]]
