"""Email-marketing service (ESP) clients (#140). See crm.esp.base for what the CRM may do
in an ESP and crm.esp.allowlist for how anything else is refused before it leaves the
process. Provider: Brevo (docs/adr/0003-newsletter-esp.md)."""

from collections.abc import Awaitable, Callable

import httpx

from crm.esp.base import EspClient
from crm.esp.brevo import BrevoClient

PROVIDERS = ("brevo",)


def esp_client(
    provider: str,
    api_key: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    sleep: Callable[[float], Awaitable[None]] | None = None,
) -> EspClient:
    """The client for `provider`. `api_key` is the decrypted key (crm.security.keyring);
    nothing keeps it beyond the client's lifetime."""
    if provider == "brevo":
        if sleep is None:
            return BrevoClient(api_key, transport=transport)
        return BrevoClient(api_key, transport=transport, sleep=sleep)
    raise ValueError(f"unknown ESP provider {provider!r}")
