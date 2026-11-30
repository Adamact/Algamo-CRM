"""Every route under /api/o/ is an `org_endpoint` with valid metadata (#17)."""

from typing import Any

import pytest
from fastapi import FastAPI, routing

from crm.main import create_app
from crm.tenant.context import OrgContextDep
from crm.tenant.endpoints import (
    NO_RECORD_INPUT,
    EndpointDefinitionError,
    OrgEndpoint,
    endpoint_meta,
    org_endpoint,
    validate,
)
from crm.tenant.routing import org_router


def org_routes(app: FastAPI) -> list[Any]:
    return [
        c
        for c in routing.iter_route_contexts(app.routes)
        if hasattr(c, "dependant") and (c.path or "").startswith("/api/o/")
    ]


def unregistered_org_routes(app: FastAPI) -> list[str]:
    problems = []
    for route in org_routes(app):
        meta = endpoint_meta(route.endpoint)
        if meta is None:
            problems.append(f"{sorted(route.methods)} {route.path}: not an org_endpoint")
            continue
        try:
            validate(meta)
        except EndpointDefinitionError as error:
            problems.append(str(error))
    return problems


@pytest.fixture
def app() -> FastAPI:
    return create_app()


def test_every_org_route_is_a_registered_org_endpoint(app: FastAPI) -> None:
    assert org_routes(app), "expected at least /api/o/{org_slug}/context"
    assert unregistered_org_routes(app) == []


def test_a_plain_route_under_api_o_is_caught(app: FastAPI) -> None:
    router = org_router()

    @router.get("/companies")
    async def companies(ctx: OrgContextDep) -> list[str]:
        return []

    app.include_router(router, prefix="/api")

    assert unregistered_org_routes(app) == [
        "['GET'] /api/o/{org_slug}/companies: not an org_endpoint"
    ]


def test_a_registered_endpoint_passes(app: FastAPI) -> None:
    router = org_router()

    @org_endpoint(
        router, "GET", "/companies", permission="records.read", kind="list", isolation=lambda: None
    )
    async def companies(ctx: OrgContextDep) -> list[str]:
        return []

    app.include_router(router, prefix="/api")

    assert unregistered_org_routes(app) == []


@pytest.mark.parametrize("reason", [None, "", "   "])
def test_no_record_input_needs_a_reason(reason: str | None) -> None:
    with pytest.raises(EndpointDefinitionError, match="needs a reason"):
        org_endpoint(
            org_router(),
            "GET",
            "/stats",
            permission="records.read",
            kind="read",
            isolation=NO_RECORD_INPUT,
            reason=reason,
        )


def test_isolation_must_be_a_fixture_or_no_record_input() -> None:
    with pytest.raises(EndpointDefinitionError, match="fixture builder"):
        validate(OrgEndpoint("GET", "/x", "records.read", "read", "sure"))


def test_metadata_is_validated_even_when_set_by_hand(app: FastAPI) -> None:
    router = org_router()

    async def stats(ctx: OrgContextDep) -> dict[str, int]:
        return {}

    stats.__crm_org_endpoint__ = OrgEndpoint(  # type: ignore[attr-defined]
        "GET", "/stats", "records.read", "read", NO_RECORD_INPUT, reason=""
    )
    router.add_api_route("/stats", stats, methods=["GET"])
    app.include_router(router, prefix="/api")

    assert unregistered_org_routes(app) == ["GET /stats: no-record-input needs a reason"]


def test_unknown_permission_is_rejected() -> None:
    with pytest.raises(EndpointDefinitionError, match="unknown permission"):
        validate(OrgEndpoint("GET", "/x", "records.all", "read", NO_RECORD_INPUT, "r"))  # type: ignore[arg-type]
