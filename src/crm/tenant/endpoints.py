"""The org endpoint registry: every endpoint under `/api/o/{org_slug}/...` is declared
with `org_endpoint`, which adds the permission check and records metadata for the tenant
isolation suite (#20):

    router = org_router(tags=["companies"])

    @org_endpoint(router, "GET", "/companies/{company_id}", permission="records.read",
                  kind="read", isolation=company_fixture)
    async def get_company(ctx: OrgContextDep, company_id: UUID) -> ...: ...

`isolation` is either a fixture builder (#20 uses it to call the endpoint with another
organization's ids) or `NO_RECORD_INPUT` together with a `reason` saying why the endpoint
takes no record ids. tests/unit/test_endpoint_registry.py fails on any route under
/api/o/ without this metadata.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from fastapi import APIRouter, Depends

from crm.auth.permissions import PERMISSIONS, Permission, require_permission

EndpointKind = Literal["read", "write", "list"]
NO_RECORD_INPUT = "no-record-input"
ENDPOINT_ATTR = "__crm_org_endpoint__"

IsolationFixture = Callable[..., Any]


@dataclass(frozen=True)
class OrgEndpoint:
    method: str
    path: str
    permission: Permission
    kind: EndpointKind
    isolation: IsolationFixture | str
    reason: str | None = None


class EndpointDefinitionError(ValueError):
    """An org endpoint was declared without valid metadata."""


def validate(meta: OrgEndpoint) -> None:
    if meta.permission not in PERMISSIONS:
        raise EndpointDefinitionError(f"unknown permission {meta.permission!r}")
    if meta.kind not in ("read", "write", "list"):
        raise EndpointDefinitionError(f"unknown kind {meta.kind!r}")
    if meta.isolation == NO_RECORD_INPUT:
        if not (meta.reason and meta.reason.strip()):
            raise EndpointDefinitionError(
                f"{meta.method} {meta.path}: {NO_RECORD_INPUT} needs a reason"
            )
    elif not callable(meta.isolation):
        raise EndpointDefinitionError(
            f"{meta.method} {meta.path}: isolation must be a fixture builder or {NO_RECORD_INPUT!r}"
        )


def org_endpoint(
    router: APIRouter,
    method: str,
    path: str,
    *,
    permission: Permission,
    kind: EndpointKind,
    isolation: IsolationFixture | str,
    reason: str | None = None,
    **route_kwargs: Any,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Register an org endpoint on an `org_router()` with its permission and metadata."""
    meta = OrgEndpoint(method.upper(), path, permission, kind, isolation, reason)
    validate(meta)

    def decorate(fn: Callable[..., Any]) -> Callable[..., Any]:
        setattr(fn, ENDPOINT_ATTR, meta)
        dependencies = [
            Depends(require_permission(permission)),
            *route_kwargs.pop("dependencies", []),
        ]
        router.add_api_route(
            path, fn, methods=[meta.method], dependencies=dependencies, **route_kwargs
        )
        return fn

    return decorate


def endpoint_meta(endpoint: Callable[..., Any] | None) -> OrgEndpoint | None:
    return getattr(endpoint, ENDPOINT_ATTR, None) if endpoint is not None else None


def iter_org_endpoints(app: Any) -> list[tuple[Any, OrgEndpoint | None]]:
    """Every endpoint of `app` under /api/o/ or declared with `org_endpoint`, with its
    metadata (None if missing, so a check can report it). Read-only; the isolation suite
    (#20) iterates it. FastAPI keeps included routers nested, so this walks the flattened
    route contexts (each has the full path and the endpoint function)."""
    from fastapi import routing

    found: list[tuple[Any, OrgEndpoint | None]] = []
    for route in routing.iter_route_contexts(app.routes):
        if not hasattr(route, "dependant"):
            continue
        meta = endpoint_meta(getattr(route, "endpoint", None))
        if meta is not None or route.path.startswith("/api/o/"):
            found.append((route, meta))
    return found
