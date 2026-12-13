"""**Öppna i Gmail** (#124): a prepared email as a prefilled Gmail compose window.

Gmail has no draft-only API scope (docs/adr/0004-gmail-scopes.md), so the CRM creates no
Gmail draft at all: it builds a link that opens Gmail's web compose window with the
recipients, the subject and the plain-text body filled in. No scope, no token, no
API-visible draft, no attachments. The person reads it and presses Send in Gmail (R1).

    https://mail.google.com/mail/?view=cm&authuser={email}&to={to}&cc={cc}&su={subject}&body={body}

Every value is percent-encoded as UTF-8 (å is `%C3%A5`, a line break `%0A`). The `view=cm`
format is widely used but not documented by Google, so it lives only in
`build_gmail_compose_url`, which tests/unit/test_gmail_compose_url.py pins down and which
can be swapped alone. If Google ignores `authuser`, the member switches account in Gmail.

A link over `MAX_LENGTH` characters is cut by some browsers: then the window opens with
the recipients (To and Cc) and the subject only (`body_in_url` False) and the UI copies
the text to the clipboard ("Texten är kopierad - klistra in den i mejlet"). If even that
is too long (up to 20 recipients and a long non-ASCII subject), the link leaves out the Cc
recipients, then the subject, then the last To recipients, until it fits; what is left out
is in `missing_recipients` and `subject_in_url`, and the UI shows the member exactly what
to add by hand. Nothing is dropped silently.
"""

import html
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import quote

from crm.mail.provider import ComposeUrl, DraftInput, ProviderId
from crm.mail.registry import register_compose_provider

COMPOSE_BASE = "https://mail.google.com/mail/"
# The same limit as a mailto link (crm.mail.mailto): long links are cut by browsers.
MAX_LENGTH = 1800


def _value(text: str) -> str:
    return quote(text, safe="")


def _plain(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def build_gmail_compose_url(
    *,
    to: Sequence[str],
    subject: str,
    body: str,
    cc: Sequence[str] = (),
    authuser: str | None = None,
) -> str:
    """The compose window's URL with every given field. No length check here."""
    params: list[tuple[str, str]] = [("view", "cm")]
    if authuser:
        params.append(("authuser", authuser))
    params.append(("to", ",".join(to)))
    if cc:
        params.append(("cc", ",".join(cc)))
    params.append(("su", subject))
    if body:
        params.append(("body", _plain(body)))
    return COMPOSE_BASE + "?" + "&".join(f"{key}={_value(value)}" for key, value in params)


# --- HTML templates to plain text ---------------------------------------------------------

_BLOCK = frozenset({"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "table", "tr"})


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._href: str | None = None
        self._link_text: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style", "head"):
            self._skip += 1
        elif tag == "br":
            self.parts.append("\n")
        elif tag == "li":
            self.parts.append("\n- ")
        elif tag in _BLOCK:
            self.parts.append("\n\n")
        elif tag == "a":
            self._href = dict(attrs).get("href")
            self._link_text = []

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style", "head"):
            self._skip = max(0, self._skip - 1)
        elif tag in _BLOCK:
            self.parts.append("\n\n")
        elif tag == "a" and self._href is not None:
            text = "".join(self._link_text).strip()
            href = self._href
            self._href = None
            # The address stays visible in plain text when the link text is something else.
            if href.startswith(("http://", "https://")) and href != text:
                self.parts.append(f" ({href})")

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        text = re.sub(r"\s+", " ", data)
        if self._href is not None:
            self._link_text.append(text)
        self.parts.append(text)


def html_to_text(markup: str) -> str:
    """An HTML template as plain text with its line breaks and paragraphs."""
    parser = _TextExtractor()
    parser.feed(markup)
    parser.close()
    text = html.unescape("".join(parser.parts))
    lines = [line.strip() for line in text.split("\n")]
    text = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


# --- the provider -----------------------------------------------------------------------------


@dataclass(frozen=True)
class GmailComposeProvider:
    """Drafts as a Gmail compose window: nothing on Google's side until the member acts,
    and nothing the CRM can see afterwards (the outreach item asks **Har du skickat
    mejlet?**; #125 may detect the send from Gmail metadata later)."""

    id: ProviderId = "google"
    supports_server_drafts: bool = False
    supports_attachments: bool = False
    # True once a Gmail mailbox is connected for metadata (#125).
    supports_reply_detection: bool = False

    def create_draft(self, draft: DraftInput, account_email: str | None = None) -> ComposeUrl:
        body = draft.body_text if draft.body_text.strip() else html_to_text(draft.body_html)
        to = [address.address for address in draft.to]
        cc = [address.address for address in draft.cc]
        full = build_gmail_compose_url(
            to=to, cc=cc, subject=draft.subject, body=body, authuser=account_email
        )
        if len(full) <= MAX_LENGTH:
            return ComposeUrl(kind="compose_url", url=full, body_in_url=True)
        return _without_body(to, cc, draft.subject, account_email)


def _without_body(to: list[str], cc: list[str], subject: str, authuser: str | None) -> ComposeUrl:
    """The text does not fit: the link with what does, in this order of importance: the
    To recipients, the subject, the Cc recipients. What is left out is reported."""

    def url(to_part: list[str], cc_part: list[str], with_subject: bool) -> str:
        return build_gmail_compose_url(
            to=to_part,
            cc=cc_part,
            subject=subject if with_subject else "",
            body="",
            authuser=authuser,
        )

    def composed(to_part: list[str], cc_part: list[str], with_subject: bool) -> ComposeUrl:
        missing = tuple(to[len(to_part) :]) + tuple(cc[len(cc_part) :])
        return ComposeUrl(
            kind="compose_url",
            url=url(to_part, cc_part, with_subject),
            body_in_url=False,
            subject_in_url=with_subject or not subject,
            missing_recipients=missing,
        )

    if len(url(to, cc, True)) <= MAX_LENGTH:
        return composed(to, cc, True)
    # Cc first, as many as fit (in order), then without the subject.
    if len(url(to, [], True)) <= MAX_LENGTH:
        kept = _longest_prefix(cc, lambda part: len(url(to, part, True)) <= MAX_LENGTH)
        return composed(to, kept, True)
    if len(url(to, [], False)) <= MAX_LENGTH:
        return composed(to, [], False)
    kept = _longest_prefix(to, lambda part: len(url(part, [], False)) <= MAX_LENGTH)
    return composed(kept, [], False)


def _longest_prefix(items: list[str], fits: Callable[[list[str]], bool]) -> list[str]:
    kept: list[str] = []
    for item in items:
        if not fits([*kept, item]):
            break
        kept.append(item)
    return kept


register_compose_provider("google", GmailComposeProvider)
