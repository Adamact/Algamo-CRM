"""`POST /api/csp-report`: Content-Security-Policy violation reports from browsers (#103).

Public (browsers send reports without a session) and CSRF-exempt (no state changes).
Accepts `application/csp-report` and `application/reports+json`, at most 8 KB. Logs only
the violated directive and the host of the blocked URI: never the page URL, the script
sample or anything else that could carry personal data. Always 204.
"""

import json
import logging
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Request, Response

from crm.core.errors import ApiError
from crm.security.ratelimit import rate_limit

logger = logging.getLogger("crm.security.csp")

router = APIRouter(tags=["security"], dependencies=[Depends(rate_limit("csp_report"))])

MAX_BODY_BYTES = 8 * 1024
CONTENT_TYPES = ("application/csp-report", "application/reports+json", "application/json")


def _reports(payload: Any) -> list[dict[str, Any]]:
    """Both formats: `{"csp-report": {...}}` (report-uri) and `[{"type":
    "csp-violation", "body": {...}}]` (Reporting API)."""
    if isinstance(payload, dict) and isinstance(payload.get("csp-report"), dict):
        return [payload["csp-report"]]
    if isinstance(payload, list):
        return [
            item["body"]
            for item in payload
            if isinstance(item, dict) and isinstance(item.get("body"), dict)
        ]
    return []


def _host(uri: object) -> str:
    if not isinstance(uri, str) or not uri:
        return ""
    if "://" not in uri:
        return uri[:40]  # keywords such as "inline", "eval", "data"
    try:
        return urlsplit(uri).hostname or ""
    except ValueError:
        return ""


def _log_safe(value: str) -> str:
    """The report is sent by anyone's browser: no line breaks in a log field."""
    return value.replace("\r", "").replace("\n", "")


@router.post("/csp-report", status_code=204)
async def csp_report(request: Request) -> Response:
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type not in CONTENT_TYPES:
        raise ApiError(415, "unsupported_media_type")
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        raise ApiError(413, "payload_too_large")
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY_BYTES:
            raise ApiError(413, "payload_too_large")
    try:
        payload = json.loads(body or b"null")
    except ValueError:
        return Response(status_code=204)
    for report in _reports(payload)[:10]:
        directive = (
            report.get("effectiveDirective")
            or report.get("effective-directive")
            or report.get("violated-directive")
            or ""
        )
        blocked = report.get("blockedURL") or report.get("blocked-uri")
        logger.warning(
            "csp violation",
            extra={
                "directive": _log_safe(str(directive)[:60]),
                "blocked_host": _log_safe(_host(blocked)[:255]),
            },
        )
    return Response(status_code=204)
