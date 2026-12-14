"""A fake Google for the Gmail metadata sync (#125): the token and revocation endpoints and
the Gmail API reads, as an httpx.MockTransport. Fictional mailboxes only (R2).

    google = FakeGoogle(address="saga.lind@example.com")
    use_transport(google.transport())
    google.add(sender=..., to=[...], subject=..., labels=("SENT",))

It answers only what the metadata scope allows: `format=metadata` with the requested
header fields (and a `snippet`, which the sync must drop), never a body. Every request is
kept in `requests` so tests can check that only GETs reach the Gmail API.
"""

import json
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import format_datetime
from urllib.parse import parse_qs, urlsplit

import httpx

METADATA = "https://www.googleapis.com/auth/gmail.metadata"


@dataclass
class FakeMessage:
    id: str
    thread_id: str
    labels: tuple[str, ...]
    internal_date: datetime
    headers: dict[str, str]
    history_id: int


@dataclass
class FakeGoogle:
    address: str
    scope: str = METADATA
    history_id: int = 1000
    # history.list answers 404 for a start id older than this (expired history).
    oldest_history: int = 0
    messages: dict[str, FakeMessage] = field(default_factory=dict)
    # (history record id, message id, labels added or None for messageAdded)
    history: list[tuple[int, str, tuple[str, ...] | None]] = field(default_factory=list)
    requests: list[tuple[str, str]] = field(default_factory=list)
    revoked: list[str] = field(default_factory=list)
    refresh_error: str | None = None
    # The next n Gmail API calls answer 429 with Retry-After.
    rate_limited: int = 0
    # Access tokens Gmail refuses with 401.
    expired_tokens: set[str] = field(default_factory=set)
    issued: list[str] = field(default_factory=list)
    refreshes: int = 0
    no_refresh_token: bool = False

    # --- the mailbox ---------------------------------------------------------------------

    def add(
        self,
        *,
        sender: str,
        to: list[str],
        subject: str,
        labels: tuple[str, ...],
        when: datetime | None = None,
        message_id: str | None = None,
        in_reply_to: str | None = None,
        headers: dict[str, str] | None = None,
        record: bool = True,
    ) -> FakeMessage:
        when = when or datetime.now(UTC)
        self.history_id += 1
        gmail_id = secrets.token_hex(8)
        message_id = message_id or f"<{gmail_id}@mail.example.com>"
        values = {
            "From": sender,
            "To": ", ".join(to),
            "Subject": subject,
            "Date": format_datetime(when),
            "Message-ID": message_id,
            **({"In-Reply-To": in_reply_to, "References": in_reply_to} if in_reply_to else {}),
            **(headers or {}),
        }
        message = FakeMessage(gmail_id, gmail_id, labels, when, values, self.history_id)
        self.messages[gmail_id] = message
        if record:
            self.history.append((self.history_id, gmail_id, None))
        return message

    def label(self, message: FakeMessage, *labels: str) -> None:
        self.history_id += 1
        message.labels = (*message.labels, *labels)
        self.history.append((self.history_id, message.id, labels))

    # --- HTTP ----------------------------------------------------------------------------

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def gmail_requests(self) -> list[tuple[str, str]]:
        return [(m, u) for m, u in self.requests if urlsplit(u).hostname == "gmail.googleapis.com"]

    def _token(self) -> str:
        token = "ya29.fiktiv-" + secrets.token_hex(6)
        self.issued.append(token)
        return token

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append((request.method, str(request.url)))
        url = urlsplit(str(request.url))
        if url.netloc == "oauth2.googleapis.com" and url.path == "/token":
            form = parse_qs(request.content.decode())
            return self._token_endpoint(form)
        if url.netloc == "oauth2.googleapis.com" and url.path == "/revoke":
            self.revoked.append(parse_qs(request.content.decode())["token"][0])
            return httpx.Response(200, json={})
        if url.netloc == "gmail.googleapis.com":
            return self._gmail(request, url.path, parse_qs(url.query))
        return httpx.Response(404, json={"error": "unknown"})

    def _token_endpoint(self, form: dict[str, list[str]]) -> httpx.Response:
        grant = form["grant_type"][0]
        if grant == "refresh_token":
            self.refreshes += 1
            if self.refresh_error:
                return httpx.Response(400, json={"error": self.refresh_error})
            return httpx.Response(
                200,
                json={
                    "access_token": self._token(),
                    "expires_in": 3599,
                    "scope": self.scope,
                    "token_type": "Bearer",
                },
            )
        body: dict[str, object] = {
            "access_token": self._token(),
            "expires_in": 3599,
            "scope": self.scope,
            "token_type": "Bearer",
        }
        if not self.no_refresh_token:
            body["refresh_token"] = "1//fiktiv-refresh-" + secrets.token_hex(6)
        return httpx.Response(200, json=body)

    def _gmail(
        self, request: httpx.Request, path: str, query: dict[str, list[str]]
    ) -> httpx.Response:
        if request.method != "GET":
            return httpx.Response(405, json={"error": {"code": 405}})
        token = request.headers.get("authorization", "").removeprefix("Bearer ")
        if token in self.expired_tokens or token not in self.issued:
            return httpx.Response(401, json={"error": {"code": 401}})
        if self.rate_limited > 0:
            self.rate_limited -= 1
            return httpx.Response(429, headers={"Retry-After": "120"}, json={"error": {}})
        base = "/gmail/v1/users/me/"
        name = path.removeprefix(base)
        if name == "profile":
            return httpx.Response(
                200, json={"emailAddress": self.address, "historyId": str(self.history_id)}
            )
        if name == "messages":
            return self._list(query)
        if name.startswith("messages/"):
            return self._metadata(name.removeprefix("messages/"), query)
        if name == "history":
            return self._history(query)
        return httpx.Response(404, json={"error": {"code": 404}})

    def _list(self, query: dict[str, list[str]]) -> httpx.Response:
        label = query["labelIds"][0]
        size = int(query.get("maxResults", ["100"])[0])
        start = int(query.get("pageToken", ["0"])[0])
        found = sorted(
            (m for m in self.messages.values() if label in m.labels),
            key=lambda m: m.internal_date,
            reverse=True,
        )
        page = found[start : start + size]
        body: dict[str, object] = {
            "messages": [{"id": m.id, "threadId": m.thread_id} for m in page],
            "resultSizeEstimate": len(found),
        }
        if start + size < len(found):
            body["nextPageToken"] = str(start + size)
        return httpx.Response(200, json=body)

    def _metadata(self, gmail_id: str, query: dict[str, list[str]]) -> httpx.Response:
        message = self.messages.get(gmail_id)
        if message is None:
            return httpx.Response(404, json={"error": {"code": 404}})
        assert query.get("format") == ["metadata"], query  # never a body
        wanted = {name.lower() for name in query.get("metadataHeaders", [])}
        headers = [
            {"name": name, "value": value}
            for name, value in message.headers.items()
            if name.lower() in wanted
        ]
        return httpx.Response(
            200,
            json={
                "id": message.id,
                "threadId": message.thread_id,
                "labelIds": list(message.labels),
                "snippet": "Hej! Det här är början av brödtexten",
                "historyId": str(message.history_id),
                "internalDate": str(int(message.internal_date.timestamp() * 1000)),
                "payload": {"mimeType": "text/plain", "headers": headers},
                "sizeEstimate": 1234,
            },
        )

    def _history(self, query: dict[str, list[str]]) -> httpx.Response:
        start = int(query["startHistoryId"][0])
        if start < self.oldest_history:
            return httpx.Response(404, json={"error": {"code": 404}})
        records = []
        for record_id, gmail_id, added in self.history:
            if record_id <= start:
                continue
            message = self.messages[gmail_id]
            item = {
                "id": message.id,
                "threadId": message.thread_id,
                "labelIds": list(message.labels),
            }
            if added is None:
                records.append({"id": str(record_id), "messagesAdded": [{"message": item}]})
            else:
                records.append(
                    {
                        "id": str(record_id),
                        "labelsAdded": [{"message": item, "labelIds": list(added)}],
                    }
                )
        return httpx.Response(
            200, content=json.dumps({"history": records, "historyId": str(self.history_id)})
        )
