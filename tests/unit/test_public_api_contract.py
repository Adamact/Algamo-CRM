"""The public API's contract (#135, writes #136), checked without a database:

- the OpenAPI document is a structurally valid OpenAPI 3.1 document (every `$ref`
  resolves, operation ids are unique, path parameters are declared) and lists exactly the
  implemented routes. This is the CI validation of the document: it runs in the unit-test
  job, without a validator dependency;
- every /api/v1 route needs an API key and is one of the scoped resources; reads are GET,
  and every other method needs a write key and is one of the four writes per resource;
- no route touches mail or mailboxes (R1), members, settings or sessions, nothing erases
  a record, and no response field looks like a token or a secret.
"""

import ast
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI, routing
from fastapi.dependencies.models import Dependant
from starlette.routing import Mount

from crm.main import create_app
from crm.public_api import MOUNT_PATH
from crm.public_api.auth import require_api_key, require_write_key
from crm.public_api.resources import RESOURCES

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "src" / "crm" / "public_api"

SCOPED = {"companies", "people", "deals", "notes", "tasks", "quotes"}
HTTP_METHODS = {"get", "put", "post", "delete", "options", "head", "patch", "trace"}
READS = ("/{name}", "/{name}/{{record_id}}", "/{name}/{{record_id}}/history")
WRITES = (
    ("/{name}", "post"),
    ("/{name}/{{record_id}}", "patch"),
    ("/{name}/{{record_id}}", "delete"),
    ("/{name}/{{record_id}}/restore", "post"),
)
SUCCESS = {"get": "200", "post": "201", "patch": "200", "delete": "204"}
FORBIDDEN_PATH = re.compile(
    r"mail|inbox|message|draft|outreach|member|role|setting|session|token|secret|"
    r"key|password|oauth|user|webhook",
    re.I,
)
SECRET_PROPERTY = re.compile(
    r"token|secret|password|hash|api_?key|credential|client_state|refresh|access_", re.I
)


@pytest.fixture(scope="module")
def public_app() -> FastAPI:
    app = create_app()
    [mount] = [r for r in app.routes if isinstance(r, Mount) and r.path == MOUNT_PATH]
    assert isinstance(mount.app, FastAPI)
    return mount.app


@pytest.fixture(scope="module")
def document(public_app: FastAPI) -> dict[str, Any]:
    return public_app.openapi()


def _routes(app: FastAPI) -> list[Any]:
    """Every endpoint with its full path; FastAPI keeps included routers nested."""
    return [c for c in routing.iter_route_contexts(app.routes) if hasattr(c, "dependant")]


def _depends_on(dependant: Dependant, target: Any) -> bool:
    return any(d.call is target or _depends_on(d, target) for d in dependant.dependencies)


def _refs(node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "$ref" and isinstance(value, str):
                yield value
            else:
                yield from _refs(value)
    elif isinstance(node, list):
        for item in node:
            yield from _refs(item)


def _properties(node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "properties" and isinstance(value, dict):
                yield from value
            yield from _properties(value)
    elif isinstance(node, list):
        for item in node:
            yield from _properties(item)


# --- the document -----------------------------------------------------------------------


def test_the_document_is_openapi_3_1_with_info_and_paths(document: dict[str, Any]) -> None:
    assert document["openapi"].startswith("3.1.")
    assert document["info"]["title"]
    assert document["info"]["version"] == "1"
    assert set(document) <= {"openapi", "info", "paths", "components", "servers", "tags"}
    assert all(path.startswith("/") for path in document["paths"])


def test_every_ref_resolves(document: dict[str, Any]) -> None:
    for ref in _refs(document):
        assert ref.startswith("#/"), ref
        node: Any = document
        for part in ref[2:].split("/"):
            assert part in node, ref
            node = node[part]


def test_every_operation_is_well_formed(document: dict[str, Any]) -> None:
    operation_ids = []
    for path, item in document["paths"].items():
        templated = set(re.findall(r"{(\w+)}", path))
        for method, operation in item.items():
            assert method in HTTP_METHODS, (path, method)
            operation_ids.append(operation["operationId"])
            success = "200" if path.endswith("/restore") else SUCCESS[method]
            assert success in operation["responses"], (path, method)
            if success != "204":
                content = operation["responses"][success]["content"]
                assert content["application/json"]["schema"], (path, method)
            params = operation.get("parameters", [])
            for param in params:
                assert param["in"] in {"path", "query", "header", "cookie"}
                assert param["name"] and "schema" in param
            declared = {p["name"] for p in params if p["in"] == "path"}
            assert declared == templated, path
            assert all(p["required"] for p in params if p["in"] == "path")
            assert operation["security"] == [{"ApiKey": []}], path
            for status in ("401", "429"):
                assert status in operation["responses"], (path, status)
            if method != "get":
                for status in ("403", "409", "422"):
                    assert status in operation["responses"], (path, method, status)
    assert len(operation_ids) == len(set(operation_ids))


def test_the_security_scheme_is_a_bearer_key(document: dict[str, Any]) -> None:
    assert document["components"]["securitySchemes"]["ApiKey"] == {
        "type": "http",
        "scheme": "bearer",
        "description": document["components"]["securitySchemes"]["ApiKey"]["description"],
    }


def test_the_document_matches_the_implemented_routes(
    public_app: FastAPI, document: dict[str, Any]
) -> None:
    implemented = {(r.path, m.lower()) for r in _routes(public_app) for m in r.methods}
    documented = {(path, m) for path, item in document["paths"].items() for m in item}

    assert implemented == documented
    expected = {(path.format(name=name), "get") for name in SCOPED for path in READS} | {
        (path.format(name=name), method) for name in SCOPED for path, method in WRITES
    }
    assert documented == expected


# --- what the API may touch -------------------------------------------------------------


def test_every_route_needs_an_api_key_and_every_write_a_write_key(public_app: FastAPI) -> None:
    routes = _routes(public_app)

    assert routes
    for route in routes:
        assert _depends_on(route.dependant, require_api_key), route.path
        if route.methods != {"GET"}:
            assert route.methods <= {"POST", "PATCH", "DELETE"}, route.path
            assert _depends_on(route.dependant, require_write_key), route.path


def test_nothing_in_the_api_erases_a_record() -> None:
    """DELETE is a soft delete through the domain services: no SQL delete of a record,
    no GDPR erasure, no merge or purge code (R4)."""
    for module in PACKAGE.glob("*.py"):
        source = module.read_text(encoding="utf-8").lower()
        deletes = set(re.findall(r"delete\s+from\s+(\w+)", source))
        assert deletes <= {"api_idempotency_keys"}, module.name
        assert not {
            name
            for name in _imports(module)
            if name.startswith(("crm.gdpr", "crm.merge", "crm.tenant.offboarding"))
        }, module.name


def test_writes_reuse_only_the_record_field_models_of_the_app() -> None:
    """The write bodies are the app's own field models; nothing from settings, members,
    mail or sessions."""
    app_modules = {
        name.rsplit(".", 1)[0] if name.count(".") > 2 else name
        for module in PACKAGE.glob("*.py")
        for name in _imports(module)
        if name.startswith("crm.api.")
    }
    assert app_modules <= {
        "crm.api.companies",
        "crm.api.deals",
        "crm.api.people",
        "crm.api.quotes",
    }


def test_only_the_scoped_resources_are_exposed(public_app: FastAPI) -> None:
    assert {resource.name for resource in RESOURCES} == SCOPED
    for route in _routes(public_app):
        assert route.path.split("/")[1] in SCOPED, route.path
        assert not FORBIDDEN_PATH.search(route.path), route.path


def test_no_response_field_looks_like_a_secret(document: dict[str, Any]) -> None:
    names = set(_properties(document["components"]["schemas"]))

    assert names
    assert sorted(n for n in names if SECRET_PROPERTY.search(n)) == []


def test_no_schema_describes_mail_or_mailboxes(document: dict[str, Any]) -> None:
    schemas = set(document["components"]["schemas"])

    # A contact's addresses are CRM data (PersonEmail); there is no message or mailbox.
    assert not {
        s for s in schemas if re.search(r"message|draft|mailbox|mail_?account|member", s, re.I)
    }
    assert not set(_properties(document["components"]["schemas"])) & {
        "messages",
        "subject",
        "mail_account",
        "mailbox",
        "thread_id",
        "web_link",
    }


def _imports(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
            found |= {f"{node.module}.{alias.name}" for alias in node.names}
        elif isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
    return found


@pytest.mark.parametrize("module", sorted(PACKAGE.glob("*.py")), ids=lambda p: p.name)
def test_the_package_never_imports_mail_code(module: Path) -> None:
    imports = _imports(module)

    assert not {
        name
        for name in imports
        if name.startswith(("crm.mail", "crm.auth.microsoft", "crm.follow_ups"))
        or re.match(r"crm\.api\.(mail|email|record_emails|webhooks)", name)
    }


def test_the_public_api_is_mounted_outside_the_session_routes() -> None:
    app = create_app()
    mounts = [r.path for r in app.routes if isinstance(r, Mount)]

    assert mounts == [MOUNT_PATH]
    # Mounted before /api, so no session route can shadow it.
    first_api = next(i for i, r in enumerate(app.routes) if getattr(r, "path", "") == MOUNT_PATH)
    assert all(not str(getattr(r, "path", "")).startswith("/api/") for r in app.routes[:first_api])
