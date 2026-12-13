"""An in-memory ESP for tests (#140): implements EspClient, keeps lists, contacts, opt-outs
and webhooks in dictionaries, and records every call in `calls` as (method, arguments).
Tests set `fail_with` to make the next call raise."""

import hmac
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from crm.esp.base import EspAuthError, EspContact, EspContactState, EspError, EspEvent


@dataclass
class FakeWebhook:
    id: str
    url: str
    events: tuple[EspEvent, ...]
    secret: str


@dataclass
class FakeEspClient:
    provider: str = "fake"
    valid: bool = True
    lists: dict[str, str] = field(default_factory=dict)  # name -> id
    members: dict[str, dict[str, dict[str, str]]] = field(default_factory=dict)  # list -> email
    contacts: dict[str, dict[str, str]] = field(default_factory=dict)  # email -> attributes
    opted_out: dict[str, datetime] = field(default_factory=dict)  # email -> when
    double_opt_ins: list[dict[str, Any]] = field(default_factory=list)
    webhooks: dict[str, FakeWebhook] = field(default_factory=dict)
    calls: list[tuple[str, tuple[Any, ...]]] = field(default_factory=list)
    fail_with: EspError | None = None

    def _record(self, method: str, *args: Any) -> None:
        self.calls.append((method, args))
        if self.fail_with is not None:
            error, self.fail_with = self.fail_with, None
            raise error

    async def verify_credentials(self) -> None:
        self._record("verify_credentials")
        if not self.valid:
            raise EspAuthError("account.get", 401, "unauthorized")

    async def ensure_list(self, name: str) -> str:
        self._record("ensure_list", name)
        if name not in self.lists:
            self.lists[name] = str(len(self.lists) + 1)
        list_id = self.lists[name]
        self.members.setdefault(list_id, {})
        return list_id

    async def upsert_contacts(self, list_id: str, contacts: Sequence[EspContact]) -> None:
        self._record("upsert_contacts", list_id, tuple(contacts))
        members = self.members.setdefault(list_id, {})
        for contact in contacts:
            attributes = {**self.contacts.get(contact.email, {}), **contact.attributes}
            self.contacts[contact.email] = attributes
            members[contact.email] = attributes

    async def remove_from_list(self, list_id: str, emails: Sequence[str]) -> None:
        self._record("remove_from_list", list_id, tuple(emails))
        for email in emails:
            self.members.get(list_id, {}).pop(email, None)

    async def delete_contact(self, email: str) -> bool:
        self._record("delete_contact", email)
        existed = self.contacts.pop(email, None) is not None
        for members in self.members.values():
            members.pop(email, None)
        self.opted_out.pop(email, None)
        return existed

    async def get_contact(self, email: str) -> EspContactState | None:
        self._record("get_contact", email)
        if email not in self.contacts:
            return None
        lists = tuple(lid for lid, members in self.members.items() if email in members)
        return EspContactState(email, lists, email in self.opted_out)

    async def start_double_opt_in(
        self,
        email: str,
        attributes: Mapping[str, str],
        list_id: str,
        template_ref: str,
        redirect_url: str,
    ) -> None:
        self._record(
            "start_double_opt_in", email, dict(attributes), list_id, template_ref, redirect_url
        )
        self.double_opt_ins.append(
            {
                "email": email,
                "attributes": dict(attributes),
                "list_id": list_id,
                "template_ref": template_ref,
                "redirect_url": redirect_url,
            }
        )

    def confirm_double_opt_in(self, email: str) -> None:
        """What the subscriber's click does: the contact joins the list."""
        request = next(r for r in reversed(self.double_opt_ins) if r["email"] == email)
        self.contacts[email] = request["attributes"]
        self.members.setdefault(request["list_id"], {})[email] = request["attributes"]

    def opt_out(self, email: str, at: datetime) -> None:
        """What an unsubscribe, hard bounce or complaint does in the ESP."""
        self.opted_out[email] = at

    async def list_unsubscribed_since(self, since: datetime) -> list[str]:
        self._record("list_unsubscribed_since", since)
        if since.tzinfo is None:
            raise ValueError("`since` must be timezone-aware")
        return sorted(email for email, at in self.opted_out.items() if at >= since)

    async def register_webhook(self, url: str, events: Sequence[EspEvent], secret: str) -> str:
        self._record("register_webhook", url, tuple(events))  # never the secret
        existing = next((w for w in self.webhooks.values() if w.url == url), None)
        webhook_id = existing.id if existing else str(len(self.webhooks) + 1)
        self.webhooks[webhook_id] = FakeWebhook(webhook_id, url, tuple(events), secret)
        return webhook_id

    def verify_webhook(self, headers: Mapping[str, str], raw_body: bytes, secret: str) -> bool:
        if not secret:
            return False
        received = {k.lower(): v for k, v in headers.items()}.get("authorization", "")
        return hmac.compare_digest(received.encode(), f"Bearer {secret}".encode())
