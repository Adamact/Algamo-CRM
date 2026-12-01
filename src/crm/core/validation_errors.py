"""422 responses for invalid requests (#105). FastAPI's default handler echoes the
submitted values (`input`) and the validator's context (`ctx`); this one returns only
where (`loc`) and what kind (`type`) of problem each field has, so a 422 response or a
log line never repeats an email address, a name or a password."""

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from crm.core.errors import error_response


def field_errors(exc: RequestValidationError) -> list[dict[str, object]]:
    return [
        {
            "loc": [part for part in error.get("loc", ()) if isinstance(part, str | int)],
            "type": error.get("type", "value_error"),
        }
        for error in exc.errors()
    ]


async def validation_error(_request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, RequestValidationError):  # registered for that class only
        raise exc
    return error_response(422, "validation_error", details={"errors": field_errors(exc)})
