"""GET requests never change state (#103): every org GET endpoint, called on the caller's
own organization, leaves all of its data unchanged (no audit, history or business row).
CSRF protection covers only unsafe methods, so this must hold."""

import pytest
from fastapi import FastAPI

from crm.tenant.endpoints import iter_org_endpoints
from integration.conftest import AppConnection

from .conftest import ClientFactory
from .contract import _diff, call_spec, snapshot
from .fixtures import IsolationFixtures

pytestmark = pytest.mark.integration


class _Params(dict[str, str]):
    """Path parameters that are not record ids (e.g. a settings section) get a
    placeholder: the point is that nothing is written, whatever the answer."""

    def __missing__(self, key: str) -> str:
        return "isolation-test"


async def test_get_endpoints_write_nothing(
    app: FastAPI, iso: IsolationFixtures, client_as: ClientFactory, owner_conn: AppConnection
) -> None:
    client = await client_as(iso.users["ab_admin"])
    own = iso.swapped()  # fixtures name "b"'s records: now A's own
    gets = [(r.path, m) for r, m in iter_org_endpoints(app) if m and m.method == "GET"]
    assert gets

    # memberships.last_seen_at is the activity timestamp the org context refreshes on any
    # request by design (#16; no history or audit row): the one write a GET may cause.
    skip = frozenset({"memberships"})
    before = await snapshot(owner_conn, iso.a.org_id, skip=skip)
    for path, meta in gets:
        spec = await call_spec(meta, own) if callable(meta.isolation) else {"path": {}}
        params = _Params({k: str(v) for k, v in spec["path"].items()}, org_slug=iso.a.slug)
        response = await client.get(path.format_map(params))
        assert response.status_code < 500, (path, response.status_code)
    after = await snapshot(owner_conn, iso.a.org_id, skip=skip)
    assert _diff(before, after) == []
    assert {"audit_log", "record_events"} <= before.keys()
