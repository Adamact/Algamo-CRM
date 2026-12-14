"""The Gmail API client of the metadata sync (#125): read-only, and GET only.

Only the calls the sync needs, each a `GET` under
`https://gmail.googleapis.com/gmail/v1/users/me/`:

- `profile`: the mailbox's address and current historyId;
- `messages?labelIds=SENT` / `INBOX`: a label's message ids, newest first (`q` is not
  allowed with the metadata scope, so the 30-day window is applied to `internalDate`);
- `messages/{id}?format=metadata`: the header fields in `METADATA_HEADERS` and the labels,
  never a body (crm.mail.google.messages drops the `snippet` too);
- `history?historyTypes=messageAdded&historyTypes=labelAdded`: what arrived since a
  historyId.

`ALLOWED_PATHS` lists them: another method or path raises ForbiddenMailOperationError
before a request is built, and the HTTP client is a `mail_http_client`, whose request
hook refuses every send call as well (R1, #68).

Errors are `GmailError` codes, never Google's text: `unauthorized` (401: refresh the
token once), `not_found` (a message deleted meanwhile), `history_expired` (history.list
answered 404: the start id is too old, a full resync follows), `rate_limited` (429, or 403
with a rate-limit reason; `retry_after` from Retry-After), `forbidden` (another 403: the
grant lacks the scope), `unavailable` (5xx, network, timeout) and `bad_response`.

Tests inject an httpx.MockTransport (`use_transport`); nothing talks to Google in CI.
"""

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx

from crm.mail.errors import ForbiddenMailOperationError
from crm.mail.guards import mail_http_client

API_ROOT = "https://gmail.googleapis.com/gmail/v1/users/me"
HTTP_TIMEOUT_SECONDS = 20.0
PAGE_SIZE = 100
HISTORY_PAGE_SIZE = 500
# The header fields read; everything else about a message stays in Gmail.
METADATA_HEADERS = (
    "From",
    "To",
    "Cc",
    "Subject",
    "Date",
    "Message-ID",
    "In-Reply-To",
    "References",
    "Auto-Submitted",
    "X-Autoreply",
    "X-Autorespond",
    "Precedence",
    "Content-Type",
    "X-Algamo-CRM-Draft-Id",
)
ALLOWED_PATHS = re.compile(
    r"^/gmail/v1/users/me/(?:profile|messages|messages/[A-Za-z0-9_-]{1,200}|history)$"
)
_RATE_REASONS = frozenset({"ratelimitexceeded", "userratelimitexceeded", "quotaexceeded"})

_transport: httpx.AsyncBaseTransport | None = None


def use_transport(transport: httpx.AsyncBaseTransport | None) -> None:
    """Tests: answer every Google request (Gmail API and OAuth) from `transport`."""
    global _transport
    _transport = transport


def http_client() -> httpx.AsyncClient:
    """An HTTP client for Google (the Gmail API and its OAuth endpoints), send-guarded."""
    return mail_http_client(
        transport=_transport, timeout=HTTP_TIMEOUT_SECONDS, follow_redirects=False
    )


class GmailError(Exception):
    """A Gmail API call failed; `code` is for logs and status, never shown as Google's text."""

    def __init__(self, code: str, retry_after: float | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.retry_after = retry_after


@dataclass(frozen=True)
class Profile:
    email_address: str
    history_id: str


@dataclass(frozen=True)
class HistoryPage:
    # Messages that arrived in (or were labelled) SENT or INBOX, oldest record first.
    message_ids: tuple[str, ...]
    # The mailbox's history id when the page was read.
    history_id: str | None
    next_page_token: str | None
    # The id of the page's last history record: where to resume when stopping early.
    last_record_id: str | None


SYNCED_LABELS = frozenset({"SENT", "INBOX"})
SKIPPED_LABELS = frozenset({"DRAFT", "SPAM", "TRASH", "CHAT"})


def _wanted(labels: Any) -> bool:
    found = {str(label) for label in labels or ()}
    return bool(found & SYNCED_LABELS) and not (found & SKIPPED_LABELS)


def assert_allowed_gmail_request(method: str, url: str) -> None:
    parts = urlsplit(url)
    if (
        method.upper() != "GET"
        or parts.scheme != "https"
        or parts.netloc != "gmail.googleapis.com"
        or not ALLOWED_PATHS.match(parts.path)
    ):
        raise ForbiddenMailOperationError(
            f"{method.upper()} {parts.path}: not a Gmail metadata read (R1, #125)"
        )


def _retry_after(response: httpx.Response) -> float | None:
    value = response.headers.get("retry-after")
    try:
        return max(float(value), 0.0) if value else None
    except ValueError:
        return None


def _reason(response: httpx.Response) -> str:
    try:
        body = response.json()
        error = body.get("error") if isinstance(body, dict) else None
        details = error.get("errors") if isinstance(error, dict) else None
        if isinstance(details, list) and details and isinstance(details[0], dict):
            return str(details[0].get("reason") or "").lower()
        if isinstance(error, dict):
            return str(error.get("status") or "").lower()
    except ValueError:
        pass
    return ""


class GmailClient:
    """One sync run's Gmail calls with one access token (replaced after a refresh)."""

    def __init__(self, http: httpx.AsyncClient, access_token: str) -> None:
        self._http = http
        self.access_token = access_token

    async def _get(self, path: str, params: list[tuple[str, str]], kind: str) -> dict[str, Any]:
        url = f"{API_ROOT}/{path}"
        assert_allowed_gmail_request("GET", url)
        try:
            response = await self._http.get(
                url, params=params, headers={"Authorization": f"Bearer {self.access_token}"}
            )
        except httpx.HTTPError:
            raise GmailError("unavailable") from None
        status = response.status_code
        if status == 200:
            try:
                body = response.json()
            except ValueError:
                raise GmailError("bad_response") from None
            if not isinstance(body, dict):
                raise GmailError("bad_response")
            return body
        if status == 401:
            raise GmailError("unauthorized")
        if status == 404:
            raise GmailError("history_expired" if kind == "history" else "not_found")
        if status == 429 or (status == 403 and _reason(response) in _RATE_REASONS):
            raise GmailError("rate_limited", _retry_after(response))
        if status == 403:
            raise GmailError("forbidden")
        if status >= 500:
            raise GmailError("unavailable", _retry_after(response))
        raise GmailError(f"status_{status}")

    async def profile(self) -> Profile:
        body = await self._get("profile", [], "profile")
        address, history_id = body.get("emailAddress"), body.get("historyId")
        if not isinstance(address, str) or "@" not in address or history_id is None:
            raise GmailError("bad_response")
        return Profile(address.strip().lower(), str(history_id))

    async def list_message_ids(
        self, label: str, page_token: str | None
    ) -> tuple[list[str], str | None]:
        params = [("labelIds", label), ("maxResults", str(PAGE_SIZE))]
        if page_token:
            params.append(("pageToken", page_token))
        body = await self._get("messages", params, "list")
        ids = [
            str(item["id"])
            for item in body.get("messages") or []
            if isinstance(item, dict) and item.get("id")
        ]
        token = body.get("nextPageToken")
        return ids, str(token) if token else None

    async def get_metadata(self, message_id: str) -> dict[str, Any]:
        params = [("format", "metadata")]
        params += [("metadataHeaders", name) for name in METADATA_HEADERS]
        return await self._get(f"messages/{message_id}", params, "message")

    async def history(self, start_history_id: str, page_token: str | None) -> HistoryPage:
        params = [
            ("startHistoryId", start_history_id),
            ("historyTypes", "messageAdded"),
            ("historyTypes", "labelAdded"),
            ("maxResults", str(HISTORY_PAGE_SIZE)),
        ]
        if page_token:
            params.append(("pageToken", page_token))
        body = await self._get("history", params, "history")
        found: dict[str, None] = {}
        last_record: str | None = None
        for record in body.get("history") or []:
            if not isinstance(record, dict):
                continue
            last_record = str(record["id"]) if record.get("id") else last_record
            for added in record.get("messagesAdded") or []:
                message = added.get("message") if isinstance(added, dict) else None
                if (
                    isinstance(message, dict)
                    and message.get("id")
                    and _wanted(message.get("labelIds"))
                ):
                    found[str(message["id"])] = None
            for labelled in record.get("labelsAdded") or []:
                message = labelled.get("message") if isinstance(labelled, dict) else None
                added_labels = labelled.get("labelIds") if isinstance(labelled, dict) else None
                if (
                    isinstance(message, dict)
                    and message.get("id")
                    and set(added_labels or ()) & SYNCED_LABELS
                    and _wanted(message.get("labelIds"))
                ):
                    found[str(message["id"])] = None
        token = body.get("nextPageToken")
        history_id = body.get("historyId")
        return HistoryPage(
            message_ids=tuple(found),
            history_id=str(history_id) if history_id is not None else None,
            next_page_token=str(token) if token else None,
            last_record_id=last_record,
        )
