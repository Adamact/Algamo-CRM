"""The signature of an outgoing webhook (#137): the inbound forms' scheme (#123), so one
verifier serves both directions.

    X-Algamo-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256(secret, "<t>." + raw body)>
    X-Algamo-Event-Id: evt_<32 hex>       the same for every endpoint and every retry
    X-Algamo-Event-Type: deal.stage_changed

A receiver verifies the HMAC over the raw body before parsing it, refuses a timestamp more
than five minutes away from its clock, and dedupes on the event id
(docs/integrations/webhooks.md has reference verifiers in Python and Node).
"""

import json
from typing import Any

from crm.inbound.signature import HEADER, TOLERANCE_SECONDS, header_value, sign, verify

EVENT_ID_HEADER = "X-Algamo-Event-Id"
EVENT_TYPE_HEADER = "X-Algamo-Event-Type"
USER_AGENT = "Algamo-CRM-Webhooks/1"

__all__ = [
    "EVENT_ID_HEADER",
    "EVENT_TYPE_HEADER",
    "HEADER",
    "TOLERANCE_SECONDS",
    "USER_AGENT",
    "body_bytes",
    "headers",
    "sign",
    "verify",
]


def body_bytes(payload: dict[str, Any]) -> bytes:
    """The exact bytes that are signed and sent: compact JSON, keys in a fixed order."""
    return json.dumps(payload, separators=(",", ":"), sort_keys=True, ensure_ascii=False).encode(
        "utf-8"
    )


def headers(secret: str, timestamp: int, body: bytes, event_id: str, event_type: str) -> dict:
    return {
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
        HEADER: header_value(secret, timestamp, body),
        EVENT_ID_HEADER: event_id,
        EVENT_TYPE_HEADER: event_type,
    }
