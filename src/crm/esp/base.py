"""The provider-neutral email-marketing service (ESP) client (#140).

The newsletter is written and sent by a human in the ESP, never by the CRM (R1). The CRM
only keeps the ESP's contact lists in line with who may receive it (#141), takes opt-outs
back (#142) and registers signups so that the ESP sends the double-opt-in confirmation
(#143). `EspClient` is everything the CRM may do in an ESP; each provider implements it in
one module, and its HTTP client can only reach the endpoints on its allowlist
(crm.esp.allowlist), so a campaign or transactional send raises before any network I/O.

Errors are typed. Their messages carry the operation and the provider's error code, never
an API key, a request body or a full email address.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol, runtime_checkable

# Webhook events the CRM subscribes to, in provider-neutral names.
EspEvent = Literal[
    "unsubscribed", "hard_bounce", "spam", "list_addition", "contact_updated", "contact_deleted"
]
ESP_EVENTS: tuple[EspEvent, ...] = (
    "unsubscribed",
    "hard_bounce",
    "spam",
    "list_addition",
    "contact_updated",
    "contact_deleted",
)


@dataclass(frozen=True)
class EspContact:
    """One contact to put on a list. `attributes` use neutral names (`first_name`,
    `last_name`, ...); each provider maps them to its own attribute names."""

    email: str
    attributes: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class EspContactState:
    """What the ESP says about one contact (#142): the lists it is on, and whether it
    opted out of all email (unsubscribed, hard-bounced or complained)."""

    email: str
    list_ids: tuple[str, ...] = ()
    blocklisted: bool = False


class EspError(Exception):
    """An ESP call failed. `operation` is the allowlist entry's name, `code` the provider's
    error code (or `http_<status>`); neither holds personal data."""

    def __init__(self, operation: str, status: int | None, code: str) -> None:
        super().__init__(f"{operation}: {code}" + (f" (HTTP {status})" if status else ""))
        self.operation = operation
        self.status = status
        self.code = code


class EspAuthError(EspError):
    """401 or 403: the API key is wrong, expired, revoked or lacks a permission."""


class EspValidationError(EspError):
    """400 or 422: the ESP refused the request's content (an invalid email address, an
    unknown attribute or template). Not retried."""


class EspNotFound(EspError):
    """404: the list, contact or webhook does not exist."""


class EspRateLimited(EspError):
    """429 after every retry. `retry_after` is the wait the ESP asked for, in seconds."""

    def __init__(self, operation: str, retry_after: float | None) -> None:
        super().__init__(operation, 429, "rate_limited")
        self.retry_after = retry_after


class EspUnavailable(EspError):
    """5xx or a network error after every retry."""


class EspForbiddenEndpoint(Exception):
    """A request to an endpoint that is not on the provider's allowlist. Raised before the
    request leaves the process. Deliberately not an EspError: it is a bug, never a
    condition to handle."""


@runtime_checkable
class EspClient(Protocol):
    """Everything the CRM may do in an ESP. Nothing here sends a newsletter or a
    transactional email; `start_double_opt_in` makes the ESP send the confirmation the
    subscriber asked for, and nothing else."""

    async def verify_credentials(self) -> None:
        """Raise EspAuthError if the API key does not work."""

    async def ensure_list(self, name: str) -> str:
        """The id of the list called `name`, created if it does not exist."""

    async def upsert_contacts(self, list_id: str, contacts: Sequence[EspContact]) -> None:
        """Create or update the contacts and add them to the list, in batches. Never
        triggers a notification email."""

    async def remove_from_list(self, list_id: str, emails: Sequence[str]) -> None:
        """Take the addresses off the list. The contacts themselves stay."""

    async def delete_contact(self, email: str) -> bool:
        """Delete the contact everywhere in the ESP (GDPR erasure). False if it did not
        exist."""

    async def get_contact(self, email: str) -> EspContactState | None:
        """Read one contact (a webhook is a hint: #142 checks it here before a list
        addition confirms a double opt-in). None if it does not exist."""

    async def start_double_opt_in(
        self,
        email: str,
        attributes: Mapping[str, str],
        list_id: str,
        template_ref: str,
        redirect_url: str,
    ) -> None:
        """Have the ESP send its confirmation email (template `template_ref`); the contact
        joins the list only after clicking it, then lands on `redirect_url`."""

    async def list_unsubscribed_since(self, since: datetime) -> list[str]:
        """Addresses that cannot receive the newsletter (unsubscribed, hard-bounced, spam
        complaint) among contacts changed since `since` (timezone-aware). May include
        addresses that opted out earlier: reconciliation treats them the same."""

    async def register_webhook(self, url: str, events: Sequence[EspEvent], secret: str) -> str:
        """Create the webhook for `url`, or update the one already there, so that the ESP
        authenticates with `secret`. Returns the webhook's id."""

    def verify_webhook(self, headers: Mapping[str, str], raw_body: bytes, secret: str) -> bool:
        """True if the webhook request carries `secret` the way this provider sends it."""
