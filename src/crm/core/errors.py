"""API errors. The API returns machine codes, never Swedish sentences (R5):

    {"error": {"code": "invalid_credentials", "request_id": "..."}}

The frontend maps codes to catalog messages (frontend/src/lib/errors.ts).
"""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from crm.core.logging import request_id_var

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


async def _api_error(_request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, ApiError):  # registered for ApiError only
        raise exc
    return error_response(exc.status, exc.code, exc.headers, exc.details)


async def _http_error(_request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, StarletteHTTPException):  # registered for HTTPException only
        raise exc
    code = _STATUS_CODES.get(exc.status_code, "http_error")
    return error_response(exc.status_code, code, getattr(exc, "headers", None))


async def _validation_error(_request: Request, _exc: Exception) -> JSONResponse:
    # Field details are left out on purpose: they echo submitted values (emails,
    # passwords) back. Forms validate on the client; the API only says "invalid".
    return error_response(422, "validation_error")


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ApiError, _api_error)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
