"""GraphMailProvider (#69): Outlook / Microsoft 365 through Microsoft Graph.

This issue implements the connect part (authorization URL, code exchange, refresh) and
passes that part of the provider contract suite; sync is #76 and drafts are #74. Like
every provider it cannot send (R1):
scopes go through `build_scope_param`, granted scopes through `assert_no_send_scope`, and
every HTTP call through `mail_http_client`.
"""

import asyncio
import base64
import html
import json
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

import httpx

from crm.core.config import Settings
from crm.core.scrub import log_graph_error
from crm.mail.errors import ForbiddenMailScopeError
from crm.mail.graph.client import GRAPH_BASE, GraphClient, GraphError, _error_code
from crm.mail.guards import assert_no_send_scope, mail_http_client
from crm.mail.mime import DRAFT_ID_HEADER
from crm.mail.provider import (
    Address,
    CreatedDraft,
    DraftAttachment,
    DraftInput,
    DraftLink,
    DraftStatus,
    MailboxProfile,
    MailFolder,
    MessagePage,
    ProviderContext,
    ProviderMessage,
    ProviderTokenSet,
)
from crm.mail.scopes import MICROSOFT_MAIL_SCOPES, build_scope_param

TOKEN_TIMEOUT_SECONDS = 15.0

# Sync (#76): immutable ids (they survive Drafts -> Sent Items) and 50 messages a page.
SYNC_PREFER = {"Prefer": 'IdType="ImmutableId", odata.maxpagesize=50'}
MESSAGE_FIELDS = (
    "id,conversationId,internetMessageId,subject,bodyPreview,from,toRecipients,"
    "ccRecipients,bccRecipients,receivedDateTime,sentDateTime,isDraft,parentFolderId,"
    "webLink,hasAttachments"
)
MAX_BODY_CHARS = 100_000
WELL_KNOWN_FOLDER_ALIASES = ("inbox", "sentitems", "deleteditems", "junkemail")
FOLDER_FIELDS = "id,displayName,parentFolderId,childFolderCount"
MAX_FOLDER_DEPTH = 3
SEARCH_PREFER = {"Prefer": 'IdType="ImmutableId"'}
# The folders whose messages the ingestor treats by name (RECEIVING_FOLDERS, sentitems).
SEARCH_FOLDER_ALIASES = ("inbox", "sentitems", "junkemail")
# The headers reply detection needs to recognise auto-replies and bounces (#79).
KEPT_HEADERS = frozenset(
    {
        "auto-submitted",
        "x-autoreply",
        "x-autorespond",
        "x-auto-response-suppress",
        "precedence",
        "in-reply-to",
        "references",
        "content-type",
        "x-ms-exchange-generated-message-source",
        "return-path",
        # The CRM draft a sent message was (#81); the constant is in crm.mail.mime.
        "x-algamo-crm-draft-id",
    }
)
# Outlook's message class (PidTagMessageClass), read with the headers (#89): it marks
# out-of-office replies and non-delivery reports even when `internetMessageHeaders` is
# missing. Read with `$expand`, so no further scope is needed (R1).
MESSAGE_CLASS_PROPERTY = "String 0x001A"
MESSAGE_CLASS_EXPAND = f"singleValueExtendedProperties($filter=id eq '{MESSAGE_CLASS_PROPERTY}')"
READ_WRITE_SCOPE = "mail.readwrite"

# Drafts (#74). The named extended property that carries the CRM draft's id: the GUID is
# this app's own property set and must never change, or old drafts are not found again.
DRAFT_PROPERTY_ID = "String {6f1d2c8e-4b7a-4e0b-9a53-2d9c5f0e7b41} Name AlgamoCrmDraftId"
DRAFT_FIELDS = "id,webLink,internetMessageId,conversationId,createdDateTime,hasAttachments"
# Attachments (#122): smaller files go inline (base64) in one call; larger ones through an
# upload session, in sequential chunks of a multiple of 320 KiB (at most 4 MB each).
INLINE_ATTACHMENT_LIMIT = 3 * 1024 * 1024
UPLOAD_CHUNK_BYTES = 10 * 320 * 1024
UPLOAD_TIMEOUT_SECONDS = 60.0
# Where Graph's upload sessions point (outlook.office.com today). The URL carries its own
# token: it is sent no Authorization header and never logged.
UPLOAD_HOST_SUFFIXES = (".office.com", ".office365.com", ".outlook.com", ".microsoft.com")

logger = logging.getLogger("crm.mail.graph")
# A reply draft (#92): the body (the quoted thread) is read to put the CRM's text above it.
_BODY_TAG = re.compile(r"<body[^>]*>", re.IGNORECASE)
DRAFT_STATUS_FIELDS = "isDraft,sentDateTime,parentFolderId,internetMessageId,conversationId"
OUTLOOK_DRAFTS_URL = "https://outlook.office.com/mail/drafts"
OWA_WORK_HOST = "outlook.office.com"
OWA_PERSONAL_HOST = "outlook.live.com"


# Microsoft's answers that mean "the user has to sign in again" (#70). The AADSTS codes
# are in error_description; only the code is ever logged, never the description.
REAUTH_CODES = {
    "AADSTS70008": "invalid_grant",  # the refresh token expired
    "AADSTS50173": "invalid_grant",  # the password changed
    "AADSTS700082": "invalid_grant",  # unused for 90 days
    "AADSTS50076": "interaction_required",  # MFA needed
    "AADSTS50079": "interaction_required",  # MFA registration needed
    "AADSTS65001": "consent_revoked",
}


def token_error_reason(response: httpx.Response) -> str:
    """`invalid_grant`, `interaction_required`, `consent_revoked`, `transient` (5xx) or
    `token_failed`."""
    if response.status_code >= 500:
        return "transient"
    try:
        body = response.json()
    except ValueError:
        body = {}
    description = str(body.get("error_description", "")) if isinstance(body, dict) else ""
    for code, reason in REAUTH_CODES.items():
        if code in description:
            return reason
    error = body.get("error") if isinstance(body, dict) else None
    if error in ("invalid_grant", "interaction_required"):
        return str(error)
    return "token_failed"


class MailConnectError(Exception):
    """Connecting or refreshing failed. `code` is shown to the user as a catalog message:
    `not_configured`, `token_failed`, `missing_scope`, `send_scope`, `no_mailbox`, and
    for refreshes `invalid_grant`, `interaction_required`, `consent_revoked`, `transient`."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _tenant_from_id_token(id_token: str | None) -> str | None:
    """The `tid` claim. The token came straight from Microsoft's token endpoint over TLS,
    so the claims are read without verifying the signature; only the tenant id is used."""
    if not id_token or id_token.count(".") != 2:
        return None
    try:
        body = id_token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except (ValueError, json.JSONDecodeError):
        return None
    tid = claims.get("tid") if isinstance(claims, dict) else None
    return str(tid) if tid else None


class GraphMailProvider:
    id = "microsoft"
    supports_attachments = True

    def __init__(
        self,
        settings: Settings,
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._settings = settings
        self._transport = transport
        # The Graph client's Retry-After waits (tests pass a no-op).
        self._sleep = sleep

    def _graph(self, ctx: ProviderContext) -> GraphClient:
        return GraphClient(ctx.access_token, transport=self._transport, sleep=self._sleep)

    @property
    def _authority(self) -> str:
        return self._settings.microsoft_authority.rstrip("/")

    # --- connect ---------------------------------------------------------------------

    def build_authorization_url(
        self,
        state: str,
        code_challenge: str,
        redirect_uri: str,
        login_hint: str | None = None,
        scopes: tuple[str, ...] | None = None,
    ) -> str:
        """`scopes`: the mail scopes by default; "Anslut kalender" (#127) adds the
        read-only calendar scope (incremental consent). Token requests keep asking for the
        mail scopes: Microsoft's answer lists every scope consented to for Graph."""
        if not self._settings.microsoft_client_id:
            raise MailConnectError("not_configured")
        query = {
            "client_id": self._settings.microsoft_client_id,
            "response_type": "code",
            "response_mode": "query",
            "redirect_uri": redirect_uri,
            "scope": build_scope_param(scopes or MICROSOFT_MAIL_SCOPES),
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "prompt": "select_account",
        }
        if login_hint:
            query["login_hint"] = login_hint
        return f"{self._authority}/oauth2/v2.0/authorize?{urlencode(query)}"

    async def _token(self, data: dict[str, str]) -> dict[str, Any]:
        secret = self._settings.microsoft_client_secret
        if not self._settings.microsoft_client_id or secret is None:
            raise MailConnectError("not_configured")
        async with mail_http_client(
            transport=self._transport, timeout=TOKEN_TIMEOUT_SECONDS, follow_redirects=False
        ) as http:
            try:
                response = await http.post(
                    f"{self._authority}/oauth2/v2.0/token",
                    data={
                        **data,
                        "client_id": self._settings.microsoft_client_id,
                        "client_secret": secret.get_secret_value(),
                        "scope": build_scope_param(MICROSOFT_MAIL_SCOPES),
                    },
                )
            except httpx.HTTPError:
                raise MailConnectError("transient") from None
        if response.status_code != 200:
            raise MailConnectError(token_error_reason(response))
        try:
            payload: dict[str, Any] = response.json()
        except ValueError:
            raise MailConnectError("token_failed") from None
        return payload

    def _token_set(self, payload: dict[str, Any]) -> ProviderTokenSet:
        """Checks the scopes Microsoft actually granted (the `scope` field: tokens of
        personal accounts are opaque): never a send scope, always Mail.ReadWrite."""
        granted = str(payload.get("scope", "")).split()
        try:
            assert_no_send_scope(granted)
        except ForbiddenMailScopeError:
            raise MailConnectError("send_scope") from None
        if not any(scope.lower().endswith(READ_WRITE_SCOPE) for scope in granted):
            raise MailConnectError("missing_scope")
        try:
            return ProviderTokenSet(
                access_token=str(payload["access_token"]),
                refresh_token=str(payload["refresh_token"]),
                expires_at=datetime.now(UTC) + timedelta(seconds=int(payload["expires_in"])),
                granted_scopes=tuple(granted),
            )
        except (KeyError, TypeError, ValueError):
            raise MailConnectError("token_failed") from None

    async def exchange_code(
        self, code: str, code_verifier: str, redirect_uri: str
    ) -> tuple[ProviderTokenSet, MailboxProfile]:
        payload = await self._token(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "code_verifier": code_verifier,
            }
        )
        tokens = self._token_set(payload)
        async with GraphClient(tokens.access_token, transport=self._transport) as graph:
            try:
                me = await graph.get_json(
                    "/me", **{"$select": "id,displayName,mail,userPrincipalName"}
                )
            except GraphError:
                raise MailConnectError("token_failed") from None
            try:
                # Accounts without an Exchange Online mailbox fail here.
                await graph.get_json("/me/mailFolders/inbox", **{"$select": "id"})
            except GraphError:
                raise MailConnectError("no_mailbox") from None
        address = me.get("mail") or me.get("userPrincipalName")
        if not me.get("id") or not address:
            raise MailConnectError("no_mailbox")
        profile = MailboxProfile(
            provider_account_id=str(me["id"]),
            email_address=str(address),
            display_name=me.get("displayName"),
            provider_tenant_id=_tenant_from_id_token(payload.get("id_token")),
        )
        return tokens, profile

    async def refresh(self, refresh_token: str) -> ProviderTokenSet:
        payload = await self._token({"grant_type": "refresh_token", "refresh_token": refresh_token})
        return self._token_set(payload)

    # --- sync (#76) and drafts (#74) -----------------------------------------------------

    async def list_messages(
        self,
        ctx: ProviderContext,
        folder_id: str,
        cursor: str | None,
        since: datetime | None,
    ) -> MessagePage:
        """A page of the folder's delta: from `cursor` (a stored nextLink or deltaLink),
        or the start of an initial sync (`since` limits it to recent mail)."""
        async with GraphClient(
            ctx.access_token, transport=self._transport, sleep=self._sleep
        ) as graph:
            if cursor:
                payload = await graph.get_json(_graph_url(cursor), headers=SYNC_PREFER)
            else:
                params = {"$select": MESSAGE_FIELDS}
                if since is not None:
                    params["$filter"] = f"receivedDateTime ge {_graph_time(since)}"
                payload = await graph.get_json(
                    f"/me/mailFolders/{folder_id}/messages/delta", headers=SYNC_PREFER, **params
                )
        return _page(payload, folder_id)

    async def list_history(
        self,
        ctx: ProviderContext,
        folder_id: str,
        cursor: str | None,
        since: datetime | None,
    ) -> MessagePage:
        async with GraphClient(
            ctx.access_token, transport=self._transport, sleep=self._sleep
        ) as graph:
            if cursor:
                payload = await graph.get_json(_graph_url(cursor), headers=SYNC_PREFER)
            else:
                params = {"$select": MESSAGE_FIELDS, "$orderby": "receivedDateTime desc"}
                if since is not None:
                    params["$filter"] = f"receivedDateTime ge {_graph_time(since)}"
                payload = await graph.get_json(
                    f"/me/mailFolders/{folder_id}/messages", headers=SYNC_PREFER, **params
                )
        page = _page(payload, folder_id)
        return MessagePage(
            messages=page.messages, next_cursor=page.next_cursor, has_more=page.has_more
        )

    async def list_folders(self, ctx: ProviderContext) -> list[MailFolder]:
        """The folder tree, three levels deep. v1.0 has no `wellKnownName`, so the
        well-known folders are resolved by their aliases first."""
        folders: list[MailFolder] = []
        async with self._graph(ctx) as graph:
            known: dict[str, str] = {}
            for alias in WELL_KNOWN_FOLDER_ALIASES:
                try:
                    payload = await graph.get_json(f"/me/mailFolders/{alias}", **{"$select": "id"})
                except GraphError:
                    continue
                known[str(payload["id"])] = alias
            pending: list[tuple[str | None, str, int]] = [(None, "/me/mailFolders", 1)]
            while pending:
                parent, path, depth = pending.pop(0)
                url: str | None = path
                params: dict[str, str] = {"$top": "100", "$select": FOLDER_FIELDS}
                while url:
                    payload = await graph.get_json(
                        url if url.startswith("/") else _graph_url(url), **params
                    )
                    params = {}
                    for item in payload.get("value") or []:
                        folder_id = str(item["id"])
                        folders.append(
                            MailFolder(
                                folder_id,
                                str(item.get("displayName") or ""),
                                parent,
                                known.get(folder_id),
                            )
                        )
                        if int(item.get("childFolderCount") or 0) > 0 and depth < MAX_FOLDER_DEPTH:
                            pending.append(
                                (
                                    folder_id,
                                    f"/me/mailFolders/{quote(folder_id, safe='')}/childFolders",
                                    depth + 1,
                                )
                            )
                    url = payload.get("@odata.nextLink")
        return folders

    async def search_messages(
        self, ctx: ProviderContext, address: str, cursor: str | None
    ) -> MessagePage:
        """`$search="participants:<address>"` across folders (KQL). `$search` cannot be
        combined with `$filter` or `$orderby`; callers filter dates themselves (#79).

        A message's folder is its `parentFolderId`, except that the inbox, sent items and
        junk folders are named by their alias, as the delta sync names them: the ingestor
        decides direction by folder (security review 2026-12-12)."""
        async with self._graph(ctx) as graph:
            aliases: dict[str, str] = {}
            for alias in SEARCH_FOLDER_ALIASES:
                try:
                    found = await graph.get_json(
                        f"/me/mailFolders/{alias}", headers=SEARCH_PREFER, **{"$select": "id"}
                    )
                except GraphError:
                    continue
                aliases[str(found.get("id") or "")] = alias
            if cursor:
                payload = await graph.get_json(_graph_url(cursor), headers=SEARCH_PREFER)
            else:
                safe = address.replace('"', "")
                payload = await graph.get_json(
                    "/me/messages",
                    headers=SEARCH_PREFER,
                    **{
                        "$search": f'"participants:{safe}"',
                        "$top": "50",
                        "$select": MESSAGE_FIELDS,
                    },
                )
        page = _page(payload, "")
        messages = tuple(
            replace(m, folder_id=aliases.get(parent, parent))
            for m, item in zip(page.messages, _items(payload), strict=False)
            for parent in [str(item.get("parentFolderId") or "")]
        )
        return replace(page, messages=messages, delta_cursor=None)

    async def get_message(
        self,
        ctx: ProviderContext,
        provider_message_id: str,
        include_body: bool = False,
        include_headers: bool = False,
    ) -> ProviderMessage:
        """One message; the body (plain text, at most 100 000 characters) and headers
        only when asked: only for messages the ingestor stores (#76, #77)."""
        fields = MESSAGE_FIELDS
        if include_body:
            fields += ",body"
        if include_headers:
            fields += ",internetMessageHeaders"
        headers = dict(SYNC_PREFER)
        if include_body:
            headers["Prefer"] += ', outlook.body-content-type="text"'
        params = {"$select": fields}
        if include_headers:
            params["$expand"] = MESSAGE_CLASS_EXPAND
        async with GraphClient(
            ctx.access_token, transport=self._transport, sleep=self._sleep
        ) as graph:
            payload = await graph.get_json(
                f"/me/messages/{quote(provider_message_id, safe='')}",
                headers=headers,
                **params,
            )
        message = _message(payload, str(payload.get("parentFolderId") or ""))
        body = None
        if include_body:
            content = (payload.get("body") or {}).get("content")
            body = str(content)[:MAX_BODY_CHARS] if content is not None else ""
        header_map = None
        message_class = None
        if include_headers:
            header_map = {
                str(h.get("name")): str(h.get("value"))
                for h in payload.get("internetMessageHeaders") or []
                if str(h.get("name", "")).lower() in KEPT_HEADERS
            }
            message_class = _message_class(payload)
        return replace(message, body_text=body, headers=header_map, message_class=message_class)

    async def create_draft(self, ctx: ProviderContext, draft: DraftInput) -> CreatedDraft:
        """`POST /me/messages`: a draft in the mailbox's Drafts folder, never sent (R1).
        The correlation id goes into an extended property (to find the draft again) and
        an `x-` header (which travels with the message once the person sends it, #81)."""
        payload: dict[str, Any] = {
            "subject": draft.subject,
            "body": {"contentType": "HTML", "content": draft.body_html},
            "toRecipients": [_recipient(a) for a in draft.to],
            "ccRecipients": [_recipient(a) for a in draft.cc],
        }
        if draft.correlation_id:
            payload["singleValueExtendedProperties"] = [
                {"id": DRAFT_PROPERTY_ID, "value": draft.correlation_id}
            ]
            payload["internetMessageHeaders"] = [
                {"name": DRAFT_ID_HEADER, "value": draft.correlation_id}
            ]
        path = (
            f"/me/mailFolders/{quote(draft.folder_id, safe='')}/messages"
            if draft.folder_id
            else "/me/messages"
        )
        async with self._graph(ctx) as graph:
            response = await graph.request("POST", path, json=payload)
        return _created_draft(response.json())

    async def ensure_folder(self, ctx: ProviderContext, display_name: str) -> str:
        """`GET /me/mailFolders?$filter=displayName eq '…'`, else `POST /me/mailFolders`
        (#144). Two calls racing: the loser's 409 `ErrorFolderExists` looks again."""
        name = display_name.replace("'", "''")

        async def find(graph: GraphClient) -> str | None:
            payload = await graph.get_json(
                "/me/mailFolders",
                **{"$filter": f"displayName eq '{name}'", "$select": "id,displayName"},
            )
            for item in _items(payload):
                if item.get("displayName") == display_name and item.get("id"):
                    return str(item["id"])
            return None

        async with self._graph(ctx) as graph:
            found = await find(graph)
            if found is not None:
                return found
            try:
                response = await graph.request(
                    "POST", "/me/mailFolders", json={"displayName": display_name}
                )
            except GraphError as error:
                if error.status != 409:
                    raise
                found = await find(graph)
                if found is None:
                    raise
                return found
            return str(response.json()["id"])

    async def create_reply_draft(
        self, ctx: ProviderContext, message_id: str, draft: DraftInput
    ) -> CreatedDraft:
        """A reply draft in the thread of `message_id` (#92), in two calls that need only
        Mail.ReadWrite and send nothing (R1):

        1. `createReply` with `message.toRecipients` set explicitly: a reply to one's own
           sent item would otherwise be addressed to oneself. Never together with
           `comment` (Graph answers 400). Graph sets the subject prefix ("SV:", "RE:").
        2. `PATCH` of the new draft: the CRM's HTML above the quoted thread, and the
           correlation id as on every CRM draft (to find it again after a timeout)."""
        message: dict[str, Any] = {"toRecipients": [_recipient(a) for a in draft.to]}
        if draft.cc:
            message["ccRecipients"] = [_recipient(a) for a in draft.cc]
        async with self._graph(ctx) as graph:
            response = await graph.request(
                "POST",
                f"/me/messages/{quote(message_id, safe='')}/createReply",
                json={"message": message},
            )
            created: dict[str, Any] = response.json()
            item = f"/me/messages/{quote(str(created['id']), safe='')}"
            body = created.get("body")
            if not isinstance(body, dict) or body.get("content") is None:
                body = (await graph.get_json(item, **{"$select": "body"})).get("body") or {}
            patch: dict[str, Any] = {
                "body": {
                    "contentType": "HTML",
                    "content": above_thread(
                        draft.body_html,
                        str(body.get("content") or ""),
                        str(body.get("contentType") or "html"),
                    ),
                }
            }
            if draft.correlation_id:
                patch["singleValueExtendedProperties"] = [
                    {"id": DRAFT_PROPERTY_ID, "value": draft.correlation_id}
                ]
            await graph.request("PATCH", item, json=patch)
        made = _created_draft(created)
        return replace(made, subject=created.get("subject") or None)

    # --- change notifications (#84) ----------------------------------------------------

    async def create_subscription(
        self,
        ctx: ProviderContext,
        *,
        folder_id: str,
        notification_url: str,
        lifecycle_url: str,
        client_state: str,
        expires_at: datetime,
    ) -> str:
        """`POST /subscriptions` for new and changed messages of one folder; returns the
        subscription id. No resource data is requested: a notification only says that
        the folder changed, and the sync reads the mailbox as usual."""
        folder = folder_id.replace("'", "''")
        payload = {
            "changeType": "created,updated",
            "resource": f"me/mailFolders('{folder}')/messages",
            "notificationUrl": notification_url,
            "lifecycleNotificationUrl": lifecycle_url,
            "clientState": client_state,
            "expirationDateTime": _graph_time(expires_at),
        }
        async with self._graph(ctx) as graph:
            response = await graph.request("POST", "/subscriptions", json=payload)
        return str(response.json()["id"])

    async def renew_subscription(
        self, ctx: ProviderContext, subscription_id: str, expires_at: datetime
    ) -> None:
        async with self._graph(ctx) as graph:
            await graph.request(
                "PATCH",
                f"/subscriptions/{quote(subscription_id, safe='')}",
                json={"expirationDateTime": _graph_time(expires_at)},
            )

    async def delete_subscription(self, ctx: ProviderContext, subscription_id: str) -> None:
        async with self._graph(ctx) as graph:
            try:
                await graph.request("DELETE", f"/subscriptions/{quote(subscription_id, safe='')}")
            except GraphError as error:
                if error.status != 404:  # already gone is what we wanted
                    raise

    async def add_attachments(
        self, ctx: ProviderContext, draft: CreatedDraft, attachments: list[DraftAttachment]
    ) -> None:
        """Attach files to the draft (#122) with Mail.ReadWrite only; nothing is sent (R1).
        Under 3 MB: one `POST .../attachments` with a fileAttachment. Larger:
        `createUploadSession`, then the bytes PUT in sequential chunks to its uploadUrl."""
        item = f"/me/messages/{quote(draft.provider_message_id, safe='')}"
        async with self._graph(ctx) as graph:
            for attachment in attachments:
                if len(attachment.content) < INLINE_ATTACHMENT_LIMIT:
                    await graph.request(
                        "POST",
                        f"{item}/attachments",
                        json={
                            "@odata.type": "#microsoft.graph.fileAttachment",
                            "name": attachment.name,
                            "contentType": attachment.content_type,
                            "contentBytes": base64.b64encode(attachment.content).decode("ascii"),
                        },
                    )
                    continue
                response = await graph.request(
                    "POST",
                    f"{item}/attachments/createUploadSession",
                    json={
                        "AttachmentItem": {
                            "attachmentType": "file",
                            "name": attachment.name,
                            "size": len(attachment.content),
                            "contentType": attachment.content_type,
                        }
                    },
                )
                await self._upload(response.json().get("uploadUrl"), attachment.content)

    async def _upload(self, url: object, content: bytes) -> None:
        if not _is_upload_url(url):
            raise GraphError(502, "invalid_upload_url")
        assert isinstance(url, str)  # noqa: S101 - checked above
        total = len(content)
        async with mail_http_client(
            transport=self._transport, timeout=UPLOAD_TIMEOUT_SECONDS, follow_redirects=False
        ) as http:
            for start in range(0, total, UPLOAD_CHUNK_BYTES):
                chunk = content[start : start + UPLOAD_CHUNK_BYTES]
                response = await http.put(
                    url,
                    content=chunk,
                    headers={
                        "Content-Range": f"bytes {start}-{start + len(chunk) - 1}/{total}",
                        "Content-Type": "application/octet-stream",
                    },
                )
                if not response.is_success:
                    log_graph_error(logger, response)
                    raise GraphError(response.status_code, _error_code(response))

    async def delete_draft(self, ctx: ProviderContext, draft: CreatedDraft) -> None:
        async with self._graph(ctx) as graph:
            try:
                await graph.request(
                    "DELETE", f"/me/messages/{quote(draft.provider_message_id, safe='')}"
                )
            except GraphError as error:
                if error.status != 404:
                    raise

    async def find_draft(
        self, ctx: ProviderContext, correlation_id: str, folder_id: str | None = None
    ) -> CreatedDraft | None:
        value = correlation_id.replace("'", "''")
        folder = quote(folder_id, safe="") if folder_id else "drafts"
        async with self._graph(ctx) as graph:
            payload = await graph.get_json(
                f"/me/mailFolders/{folder}/messages",
                **{
                    "$filter": (
                        "singleValueExtendedProperties/Any("
                        f"ep: ep/id eq '{DRAFT_PROPERTY_ID}' and ep/value eq '{value}')"
                    ),
                    "$select": DRAFT_FIELDS,
                    "$top": "1",
                },
            )
        items = _items(payload)
        return _created_draft(items[0]) if items else None

    async def get_draft_status(self, ctx: ProviderContext, draft: CreatedDraft) -> DraftStatus:
        """`draft` while it is unsent, `sent` once the person sent it (the immutable id
        follows the message into Sent Items), `not_found` when it was deleted."""
        async with self._graph(ctx) as graph:
            try:
                payload = await graph.get_json(
                    f"/me/messages/{quote(draft.provider_message_id, safe='')}",
                    **{"$select": DRAFT_STATUS_FIELDS},
                )
            except GraphError as error:
                if error.status == 404:
                    return "not_found"
                raise
        return "draft" if payload.get("isDraft") else "sent"

    async def get_draft_link(self, ctx: ProviderContext, draft: CreatedDraft) -> DraftLink:
        """The draft's `webLink`. It may open the draft in read mode, where the person
        clicks Edit first; with MAIL_OWA_COMPOSE_DEEPLINK the compose deeplink is returned
        instead (docs/email/owa-links.md)."""
        if self._settings.mail_owa_compose_deeplink:
            return DraftLink(
                url=compose_deeplink(draft.provider_message_id, draft.web_link),
                opens_in_edit_mode=True,
            )
        link = draft.web_link
        if not link:
            async with self._graph(ctx) as graph:
                payload = await graph.get_json(
                    f"/me/messages/{quote(draft.provider_message_id, safe='')}",
                    **{"$select": "webLink"},
                )
            link = str(payload.get("webLink") or OUTLOOK_DRAFTS_URL)
        return DraftLink(url=link, opens_in_edit_mode=False)


# --- parsing Graph messages (#76) ---------------------------------------------------------


class UnexpectedCursor(ValueError):
    """A stored cursor that is not a Graph URL; never followed."""


def _graph_url(cursor: str) -> str:
    """A stored nextLink/deltaLink, checked: only Graph's own host is ever called."""
    parts = urlsplit(cursor)
    base = urlsplit(GRAPH_BASE)
    if parts.scheme != "https" or parts.netloc != base.netloc:
        raise UnexpectedCursor("cursor is not a Graph URL")
    return cursor


def _graph_time(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _time(value: object) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _address(entry: object) -> Address | None:
    if not isinstance(entry, dict):
        return None
    email = entry.get("emailAddress") or {}
    address = str(email.get("address") or "").strip()
    if not address:
        return None
    return Address(address=address, name=(str(email["name"]) if email.get("name") else None))


def compose_deeplink(message_id: str, web_link: str | None) -> str:
    """The community-reported deeplink that opens a draft in edit mode. Personal accounts
    (a `webLink` on outlook.live.com) use their own host."""
    host = OWA_PERSONAL_HOST if OWA_PERSONAL_HOST in (web_link or "") else OWA_WORK_HOST
    item = quote(message_id, safe="")
    return f"https://{host}/mail/deeplink/compose/{item}?ItemID={item}&exvsurl=1"


def above_thread(body_html: str, thread: str, content_type: str) -> str:
    """The CRM's text above the quoted thread of a reply draft: right after the thread's
    `<body>` tag, or before it all; a plain-text thread is escaped first."""
    if content_type.lower() == "text":
        lines = thread.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        quoted = "<br>".join(html.escape(line) for line in lines) if thread else ""
        return f"{body_html}<br>{quoted}" if quoted else body_html
    tag = _BODY_TAG.search(thread)
    if tag is None:
        return body_html + thread
    return thread[: tag.end()] + body_html + thread[tag.end() :]


def _recipient(address: Address) -> dict[str, Any]:
    email: dict[str, str] = {"address": address.address}
    if address.name:
        email["name"] = address.name
    return {"emailAddress": email}


def _created_draft(item: dict[str, Any]) -> CreatedDraft:
    return CreatedDraft(
        provider_message_id=str(item["id"]),
        web_link=item.get("webLink"),
        created_at=_time(item.get("createdDateTime")),
        internet_message_id=item.get("internetMessageId"),
        conversation_id=item.get("conversationId"),
        has_attachments=(
            item["hasAttachments"] if isinstance(item.get("hasAttachments"), bool) else None
        ),
    )


def _is_upload_url(url: object) -> bool:
    if not isinstance(url, str):
        return False
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    return (
        parts.scheme == "https"
        and parts.port in (None, 443)
        and any(host.endswith(suffix) for suffix in UPLOAD_HOST_SUFFIXES)
    )


def _addresses(entries: object) -> tuple[Address, ...]:
    found = (_address(e) for e in entries) if isinstance(entries, list) else ()
    return tuple(a for a in found if a is not None)


def _message_class(item: dict[str, Any]) -> str | None:
    for prop in item.get("singleValueExtendedProperties") or []:
        if (
            isinstance(prop, dict)
            and str(prop.get("id", "")).lower() == MESSAGE_CLASS_PROPERTY.lower()
            and prop.get("value")
        ):
            return str(prop["value"])
    return None


def _message(item: dict[str, Any], folder_id: str) -> ProviderMessage:
    return ProviderMessage(
        provider_message_id=str(item["id"]),
        internet_message_id=item.get("internetMessageId"),
        conversation_id=item.get("conversationId"),
        is_draft=bool(item.get("isDraft")),
        folder_id=folder_id,
        subject=str(item.get("subject") or ""),
        body_preview=str(item.get("bodyPreview") or ""),
        from_=_address(item.get("from")),
        to=_addresses(item.get("toRecipients")),
        cc=_addresses(item.get("ccRecipients")),
        bcc=_addresses(item.get("bccRecipients")),
        sent_at=_time(item.get("sentDateTime")),
        received_at=_time(item.get("receivedDateTime")),
        web_link=item.get("webLink"),
        has_attachments=bool(item.get("hasAttachments")),
    )


def _page(payload: dict[str, Any], folder_id: str) -> MessagePage:
    messages: list[ProviderMessage] = []
    removed: list[str] = []
    for item in payload.get("value") or []:
        if not isinstance(item, dict) or "id" not in item:
            continue
        if "@removed" in item:
            removed.append(str(item["id"]))
        else:
            messages.append(_message(item, folder_id))
    next_link = payload.get("@odata.nextLink")
    return MessagePage(
        messages=tuple(messages),
        removed_ids=tuple(removed),
        next_cursor=str(next_link) if next_link else None,
        has_more=bool(next_link),
        delta_cursor=None if next_link else payload.get("@odata.deltaLink"),
    )


def _items(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """The listed messages (not `@removed` entries), in order."""
    return [
        item
        for item in payload.get("value") or []
        if isinstance(item, dict) and "id" in item and "@removed" not in item
    ]
