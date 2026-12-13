"""The Brevo client (#140), the ESP the owner chose (docs/adr/0003-newsletter-esp.md).

API v3 (https://developers.brevo.com/reference), checked 2026-12-13. Every request goes
through the Brevo allowlist (crm.esp.allowlist), so the client cannot reach a campaign,
transactional, SMS or WhatsApp endpoint even if code here asked it to. Brevo's own second
barrier: the CRM's key is created restricted (Email campaigns, Transactional email, SMS and
WhatsApp = None).

- Retries: a 429 waits for `x-sib-ratelimit-reset` (or `Retry-After`) when that is at most
  MAX_WAIT_SECONDS, otherwise gives up at once with EspRateLimited. A 5xx or a network error
  is retried with backoff, except for calls that are not safe to repeat (creating a folder,
  list or webhook, and the double-opt-in confirmation, which would send a second email).
- Logs name the operation, status and Brevo's error code only: never the API key, a body,
  a URL (it can hold an address) or Brevo's error message (it can quote one).
- The API key is a plaintext string in memory only: callers decrypt it from the keyring
  (crm.security.keyring) right before building the client, and never log it.
"""

import asyncio
import hmac
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, TypeVar
from urllib.parse import quote

import httpx

from crm.esp.allowlist import BREVO, AllowlistTransport
from crm.esp.base import (
    EspAuthError,
    EspContact,
    EspContactState,
    EspEvent,
    EspForbiddenEndpoint,
    EspNotFound,
    EspRateLimited,
    EspUnavailable,
    EspValidationError,
)

logger = logging.getLogger("crm.esp.brevo")

BASE_URL = "https://api.brevo.com/v3"
TIMEOUT = httpx.Timeout(20.0, connect=5.0)
MAX_ATTEMPTS = 4
MAX_WAIT_SECONDS = 60.0
# Contacts per import call: far below Brevo's ~8 MB recommended body size.
IMPORT_BATCH = 1000
# Addresses per "remove from list" call (Brevo documents no limit; kept small).
REMOVE_BATCH = 150
PAGE_SIZE = 50
CONTACTS_PAGE_SIZE = 1000
# The folder new lists are created in (Brevo requires one).
FOLDER_NAME = "Älgamo CRM"

_ATTRIBUTES = {"first_name": "FIRSTNAME", "last_name": "LASTNAME"}
_EVENTS: dict[EspEvent, str] = {
    "unsubscribed": "unsubscribed",
    "hard_bounce": "hardBounce",
    "spam": "spam",
    "list_addition": "listAddition",
    "contact_updated": "contactUpdated",
    "contact_deleted": "contactDeleted",
}


def brevo_attributes(attributes: Mapping[str, str]) -> dict[str, str]:
    """Neutral attribute names to Brevo's (FIRSTNAME, LASTNAME, otherwise upper case)."""
    return {_ATTRIBUTES.get(key, key.upper()): value for key, value in attributes.items()}


T = TypeVar("T")


def _batches(items: Sequence[T], size: int) -> list[Sequence[T]]:
    return [items[start : start + size] for start in range(0, len(items), size)]


def _requested_wait(response: httpx.Response) -> float | None:
    for header in ("x-sib-ratelimit-reset", "Retry-After"):
        value = response.headers.get(header)
        if value is None:
            continue
        try:
            return max(float(value), 0.0)
        except ValueError:
            continue
    return None


def _error_code(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        payload = None
    code = payload.get("code") if isinstance(payload, dict) else None
    return str(code)[:64] if code else f"http_{response.status_code}"


class BrevoClient:
    provider = "brevo"

    def __init__(
        self,
        api_key: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        if not api_key:
            raise ValueError("a Brevo API key is required")
        self._http = httpx.AsyncClient(
            base_url=BASE_URL,
            transport=AllowlistTransport(BREVO, transport),
            timeout=TIMEOUT,
            follow_redirects=False,
            headers={"api-key": api_key, "Accept": "application/json"},
        )
        self._sleep = sleep

    def __repr__(self) -> str:  # never the key
        return "BrevoClient()"

    async def __aenter__(self) -> "BrevoClient":
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    # -- HTTP -----------------------------------------------------------------------------

    async def _call(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: Mapping[str, str | int] | None = None,
    ) -> httpx.Response:
        """The response of a successful call (2xx); a typed EspError otherwise."""
        for attempt in range(1, MAX_ATTEMPTS + 1):
            request = self._http.build_request(method, path, json=json, params=params)
            endpoint = BREVO.find(request.method, request.url)
            if endpoint is None:
                raise EspForbiddenEndpoint(
                    f"{request.method} {request.url.path} is not on the brevo allowlist"
                )
            last = attempt == MAX_ATTEMPTS
            try:
                response = await self._http.send(request)
            except httpx.TransportError as error:
                if endpoint.idempotent and not last:
                    await self._sleep(2.0 ** (attempt - 1))
                    continue
                self._log(endpoint.name, None, type(error).__name__)
                raise EspUnavailable(endpoint.name, None, type(error).__name__) from None
            status = response.status_code
            if response.is_success:
                return response
            code = _error_code(response)
            if status == 429:
                wait = _requested_wait(response)
                if not last and (wait is None or wait <= MAX_WAIT_SECONDS):
                    await self._sleep(wait if wait is not None else 2.0 ** (attempt - 1))
                    continue
                self._log(endpoint.name, status, code)
                raise EspRateLimited(endpoint.name, wait)
            if status >= 500:
                if endpoint.idempotent and not last:
                    wait = _requested_wait(response)
                    await self._sleep(min(wait or 2.0 ** (attempt - 1), MAX_WAIT_SECONDS))
                    continue
                self._log(endpoint.name, status, code)
                raise EspUnavailable(endpoint.name, status, code)
            self._log(endpoint.name, status, code)
            if status in (401, 403):
                raise EspAuthError(endpoint.name, status, code)
            if status == 404:
                raise EspNotFound(endpoint.name, status, code)
            raise EspValidationError(endpoint.name, status, code)
        raise AssertionError("unreachable")  # pragma: no cover

    @staticmethod
    def _log(operation: str, status: int | None, code: str) -> None:
        logger.warning(
            "esp call failed",
            extra={
                "esp_provider": "brevo",
                "esp_operation": operation,
                "status": status,
                "esp_code": code,
            },
        )

    async def _json(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        response = await self._call(method, path, **kwargs)
        payload = response.json() if response.content else {}
        return payload if isinstance(payload, dict) else {}

    async def _pages(
        self, path: str, key: str, limit: int, params: Mapping[str, str | int] | None = None
    ) -> AsyncIterator[dict[str, Any]]:
        offset = 0
        while True:
            page = await self._json(
                "GET", path, params={**(params or {}), "limit": limit, "offset": offset}
            )
            items = page.get(key) or []
            for item in items:
                if isinstance(item, dict):
                    yield item
            offset += len(items)
            if not items or len(items) < limit or offset >= int(page.get("count") or 0):
                return

    # -- EspClient ------------------------------------------------------------------------

    async def verify_credentials(self) -> None:
        await self._call("GET", "/account")

    async def ensure_list(self, name: str) -> str:
        async for item in self._pages("/contacts/lists", "lists", PAGE_SIZE):
            if item.get("name") == name:
                return str(item["id"])
        folder_id = await self._folder_id()
        created = await self._json(
            "POST", "/contacts/lists", json={"name": name, "folderId": folder_id}
        )
        return str(created["id"])

    async def _folder_id(self) -> int:
        async for item in self._pages("/contacts/folders", "folders", PAGE_SIZE):
            if item.get("name") == FOLDER_NAME:
                return int(item["id"])
        created = await self._json("POST", "/contacts/folders", json={"name": FOLDER_NAME})
        return int(created["id"])

    async def upsert_contacts(self, list_id: str, contacts: Sequence[EspContact]) -> None:
        for batch in _batches(contacts, IMPORT_BATCH):
            await self._call(
                "POST",
                "/contacts/import",
                json={
                    "jsonBody": [
                        {"email": c.email, "attributes": brevo_attributes(c.attributes)}
                        for c in batch
                    ],
                    "listIds": [int(list_id)],
                    "updateExistingContacts": True,
                    "emptyContactsAttributes": False,
                    # No "import finished" email to the account owner.
                    "disableNotification": True,
                },
            )

    async def remove_from_list(self, list_id: str, emails: Sequence[str]) -> None:
        for batch in _batches(emails, REMOVE_BATCH):
            await self._call(
                "POST",
                f"/contacts/lists/{int(list_id)}/contacts/remove",
                json={"emails": list(batch)},
            )

    async def delete_contact(self, email: str) -> bool:
        try:
            await self._call(
                "DELETE",
                f"/contacts/{quote(email, safe='@')}",
                params={"identifierType": "email_id"},
            )
        except EspNotFound:
            return False
        return True

    async def get_contact(self, email: str) -> EspContactState | None:
        try:
            contact = await self._json(
                "GET",
                f"/contacts/{quote(email, safe='@')}",
                params={"identifierType": "email_id"},
            )
        except EspNotFound:
            return None
        lists = contact.get("listIds") or []
        return EspContactState(
            email=str(contact.get("email") or email),
            list_ids=tuple(str(list_id) for list_id in lists if isinstance(list_id, int | str)),
            blocklisted=bool(contact.get("emailBlacklisted")),
        )

    async def start_double_opt_in(
        self,
        email: str,
        attributes: Mapping[str, str],
        list_id: str,
        template_ref: str,
        redirect_url: str,
    ) -> None:
        if not template_ref.isdigit():
            raise ValueError("a Brevo template reference is the template's numeric id")
        # The one call that makes Brevo send an email: the confirmation the subscriber
        # asked for by signing up (#143). Never marketing, never retried after a 5xx.
        await self._call(
            "POST",
            "/contacts/doubleOptinConfirmation",
            json={
                "email": email,
                "attributes": brevo_attributes(attributes),
                "includeListIds": [int(list_id)],
                "templateId": int(template_ref),
                "redirectionUrl": redirect_url,
            },
        )

    async def list_unsubscribed_since(self, since: datetime) -> list[str]:
        if since.tzinfo is None:
            raise ValueError("`since` must be timezone-aware")
        utc = since.astimezone(UTC)
        stamp = utc.strftime("%Y-%m-%dT%H:%M:%S.") + f"{utc.microsecond // 1000:03d}Z"
        params = {"modifiedSince": stamp, "sort": "asc"}
        emails: list[str] = []
        async for contact in self._pages("/contacts", "contacts", CONTACTS_PAGE_SIZE, params):
            email = contact.get("email")
            # Blocklisted: unsubscribed from all email, hard-bounced or complained. A list
            # unsubscribe counts too: the opt-out wins.
            if email and (contact.get("emailBlacklisted") or contact.get("listUnsubscribed")):
                emails.append(str(email))
        return emails

    async def register_webhook(self, url: str, events: Sequence[EspEvent], secret: str) -> str:
        if not secret:
            raise ValueError("a webhook secret is required")
        body = {
            "description": "Älgamo CRM",
            "events": [_EVENTS[event] for event in events],
            "auth": {"type": "bearer", "token": secret},
            "batched": False,
        }
        existing = await self._json("GET", "/webhooks", params={"type": "marketing"})
        for webhook in existing.get("webhooks") or []:
            if isinstance(webhook, dict) and webhook.get("url") == url:
                await self._call("PUT", f"/webhooks/{int(webhook['id'])}", json=body)
                return str(webhook["id"])
        created = await self._json(
            "POST", "/webhooks", json={**body, "url": url, "type": "marketing"}
        )
        return str(created["id"])

    def verify_webhook(self, headers: Mapping[str, str], raw_body: bytes, secret: str) -> bool:
        """Brevo does not sign webhooks; it sends the bearer token it was registered with.
        #142 also checks Brevo's IP ranges and re-reads the contact before acting."""
        if not secret:
            return False
        lowered = {key.lower(): value for key, value in headers.items()}
        received = lowered.get("authorization", "")
        expected = f"Bearer {secret}"
        return hmac.compare_digest(received.encode(), expected.encode())
