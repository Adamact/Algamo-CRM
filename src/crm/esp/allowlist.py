"""The ESP endpoint allowlist (#140): every request an ESP client makes is checked against
an explicit list of (method, path template) entries for its provider, in the HTTP
transport, before anything leaves the process. Anything else raises EspForbiddenEndpoint.

No entry may send, schedule or trigger email: `send_capable_entries()` checks the list
against crm.security.forbidden_scopes.FORBIDDEN_ESP_ENDPOINTS, and
tests/unit/test_no_esp_send.py fails if it finds one. The single entry that makes the ESP
send anything is Brevo's double-opt-in confirmation (`contacts.double_opt_in`): an email
the subscriber asked for by signing up, never marketing (docs/adr/0003-newsletter-esp.md).
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

import httpx

from crm.esp.base import EspForbiddenEndpoint
from crm.security.forbidden_scopes import is_forbidden_esp_endpoint

_PARAM_RE = re.compile(r"\{[a-z_]+\}")
# A path parameter: one segment, with nothing that could change the path.
_SEGMENT = r"[^/?#\s]+"
_SEND_WORDS = re.compile(r"send|schedule|smtp|campaign|automation|sms|whatsapp|batch", re.I)


@dataclass(frozen=True)
class Endpoint:
    """One allowed call. `name` names it in logs and errors; `idempotent` says whether a
    5xx or a network error may be retried (a 429 is always retried: the ESP refused it
    before doing anything)."""

    name: str
    method: str
    template: str
    idempotent: bool = True
    _pattern: re.Pattern[str] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        parts = _PARAM_RE.split(self.template)
        regex = _SEGMENT.join(re.escape(part) for part in parts)
        object.__setattr__(self, "_pattern", re.compile(f"^{regex}$"))

    def matches(self, method: str, path: str) -> bool:
        return method.upper() == self.method and self._pattern.match(path) is not None


@dataclass(frozen=True)
class Allowlist:
    provider: str
    host: str
    endpoints: tuple[Endpoint, ...]

    def find(self, method: str, url: httpx.URL) -> Endpoint | None:
        if url.scheme != "https" or url.host != self.host or url.port not in (None, 443):
            return None
        # The raw (still percent-encoded) path: an encoded "/" in an address stays inside
        # its segment instead of making a new one.
        path = url.raw_path.decode("ascii").split("?", 1)[0]
        return next((e for e in self.endpoints if e.matches(method, path)), None)


def send_capable_entries(endpoints: Iterable[Endpoint]) -> list[Endpoint]:
    """Entries that could send, schedule or trigger email: a forbidden ESP path, or a path
    with a send-like word in it. Must be empty for every provider's allowlist."""
    return [
        endpoint
        for endpoint in endpoints
        if is_forbidden_esp_endpoint(endpoint.template) or _SEND_WORDS.search(endpoint.template)
    ]


BREVO = Allowlist(
    provider="brevo",
    host="api.brevo.com",
    endpoints=(
        Endpoint("account.get", "GET", "/v3/account"),
        Endpoint("folders.list", "GET", "/v3/contacts/folders"),
        Endpoint("folders.create", "POST", "/v3/contacts/folders", idempotent=False),
        Endpoint("lists.list", "GET", "/v3/contacts/lists"),
        Endpoint("lists.create", "POST", "/v3/contacts/lists", idempotent=False),
        # An upsert: repeating it changes nothing. disableNotification is always set.
        Endpoint("contacts.import", "POST", "/v3/contacts/import"),
        Endpoint("lists.remove_contacts", "POST", "/v3/contacts/lists/{list_id}/contacts/remove"),
        Endpoint("contacts.list", "GET", "/v3/contacts"),
        Endpoint("contacts.get", "GET", "/v3/contacts/{identifier}"),
        Endpoint("contacts.delete", "DELETE", "/v3/contacts/{identifier}"),
        # The only call that makes Brevo send an email: the double-opt-in confirmation the
        # subscriber asked for (#143). Never retried after a 5xx: a repeat would send a
        # second confirmation.
        Endpoint(
            "contacts.double_opt_in",
            "POST",
            "/v3/contacts/doubleOptinConfirmation",
            idempotent=False,
        ),
        Endpoint("webhooks.list", "GET", "/v3/webhooks"),
        Endpoint("webhooks.create", "POST", "/v3/webhooks", idempotent=False),
        Endpoint("webhooks.update", "PUT", "/v3/webhooks/{webhook_id}"),
    ),
)

ALLOWLISTS: dict[str, Allowlist] = {BREVO.provider: BREVO}


class AllowlistTransport(httpx.AsyncBaseTransport):
    """Refuses every request that is not on `allowlist`, then hands the rest to `inner`
    (the real network transport, or httpx.MockTransport in tests)."""

    def __init__(self, allowlist: Allowlist, inner: httpx.AsyncBaseTransport | None = None):
        self._allowlist = allowlist
        self._inner = inner or httpx.AsyncHTTPTransport()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        endpoint = self._allowlist.find(request.method, request.url)
        if endpoint is None:
            # The path, not the URL: a query string could hold an address.
            raise EspForbiddenEndpoint(
                f"{request.method} {request.url.host}{request.url.path} is not on the"
                f" {self._allowlist.provider} allowlist (R1: the CRM never sends email)"
            )
        request.extensions["crm_esp_endpoint"] = endpoint
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()
