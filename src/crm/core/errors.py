"""API errors. The API returns machine codes, never Swedish sentences (R5):

    {"error": {"code": "invalid_credentials", "request_id": "..."}}

The frontend maps codes to catalog messages (frontend/src/lib/errors.ts).
"""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from crm.core.logging import request_id_var

security_logger = logging.getLogger("crm.security")

# Codes for plain HTTP errors raised by the framework itself.
_STATUS_CODES = {
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    429: "rate_limited",
}


class ApiError(Exception):
    """Raise from endpoints and dependencies to return `{"error": {"code": ...}}`.

    `details` adds fields next to the code, e.g. `organization_name` for
    `membership_deactivated`. Never put submitted values or secrets there.
    """

    def __init__(
        self,
        status: int,
        code: str,
        headers: dict[str, str] | None = None,
        *,
        details: dict[str, object] | None = None,
    ) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.headers = headers
        self.details = details or {}


def error_response(
    status: int,
    code: str,
    headers: dict[str, str] | None = None,
    details: dict[str, object] | None = None,
) -> JSONResponse:
    body = {"error": {**(details or {}), "code": code, "request_id": request_id_var.get()}}
    return JSONResponse(body, status_code=status, headers=headers)


async def _api_error(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, ApiError):  # registered for ApiError only
        raise exc
    if exc.status == 404:
        log_org_denial(request)
    return error_response(exc.status, exc.code, exc.headers, exc.details)


def log_org_denial(request: Request) -> None:
    """`security.cross_org_denied` (#105) for a 404 on an organization's route: an id of
    another organization (or one that does not exist: the API cannot tell them apart
    without looking outside the caller's organization). Ids and the route template only,
    never record contents; the formatter adds user_id, org_id and request_id. Find
    repeats with `journalctl --namespace=crm -u crm-api -g security.cross_org_denied`."""
    path = request.url.path
    if not path.startswith("/api/o/"):
        return
    from crm.audit.service import path_ids
    from crm.core.middleware import _route_template

    security_logger.warning(
        "security.cross_org_denied",
        extra={
            "route": _route_template(request.scope),
            "requested_ids": path_ids(request.scope),
            "org_slug": request.path_params.get("org_slug"),
        },
    )


async def _http_error(_request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, StarletteHTTPException):  # registered for HTTPException only
        raise exc
    code = _STATUS_CODES.get(exc.status_code, "http_error")
    return error_response(exc.status_code, code, getattr(exc, "headers", None))


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ApiError, _api_error)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    # Field locations and error types only, never the submitted values (#105).
    from crm.core.validation_errors import validation_error

    app.add_exception_handler(RequestValidationError, validation_error)
