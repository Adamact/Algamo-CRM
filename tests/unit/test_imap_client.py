"""The IMAP pieces without a server (#126): the command allowlist (R1), LIST and FETCH
parsing, Drafts/Sent folder choice, headers to ProviderMessage, the draft message, the
address checks and the production refusals. GreenMail runs the rest
(tests/integration/test_imap_provider.py)."""

import asyncio
from datetime import UTC, datetime, timedelta
from email import message_from_bytes, policy

import pytest
from pydantic import ValidationError

from crm.core.config import Settings, get_settings
from crm.core.errors import ApiError
from crm.mail.imap import client
from crm.mail.imap.client import (
    FETCH_ITEMS,
    FetchedHeaders,
    Folder,
    ForbiddenImapCommand,
    ImapAccount,
    ImapError,
    ImapSession,
    parse_fetch,
    parse_list,
    search_date,
)
from crm.mail.imap.folders import by_name, pick_drafts, pick_sent
from crm.mail.imap.messages import to_provider_message
from crm.mail.imap.service import connect_error, normalize_host
from crm.mail.imap.sync import backoff
from crm.mail.mime import build_draft_message, new_message_id
from crm.mail.provider import Address, DraftAttachment
from crm.mail.providers.imap import ImapProvider

# --- R1: the client only knows the commands the CRM needs ------------------------------------


@pytest.mark.parametrize(
    "command",
    ["STORE", "COPY", "MOVE", "EXPUNGE", "DELETE", "RENAME", "GENURLAUTH", "AUTHENTICATE"],
)
def test_commands_outside_the_allowlist_never_reach_the_socket(command: str) -> None:
    guarded = object.__new__(client._GuardedImap)
    with pytest.raises(ForbiddenImapCommand):
        guarded._command(command)


@pytest.mark.parametrize("command", ["STORE", "COPY", "MOVE", "EXPUNGE"])
def test_uid_commands_other_than_search_and_fetch_are_refused(command: str) -> None:
    session = ImapSession(object.__new__(client._GuardedImap))
    with pytest.raises(ForbiddenImapCommand):
        session._uid(command, "1", "+FLAGS (\\Deleted)")


def test_only_header_fields_are_ever_fetched() -> None:
    assert "BODY.PEEK[HEADER.FIELDS (" in FETCH_ITEMS
    for whole in ("RFC822", "BODY[]", "BODY.PEEK[]", "BODY[TEXT]", "BODYSTRUCTURE"):
        assert whole not in FETCH_ITEMS.replace("BODY.PEEK[HEADER.FIELDS", "")
    assert "AUTO-SUBMITTED" in FETCH_ITEMS and "X-ALGAMO-CRM-DRAFT-ID" in FETCH_ITEMS


def test_the_provider_has_nothing_that_sends() -> None:
    names = [name for name in dir(ImapProvider) if "send" in name.lower()]
    assert names == []
    assert ImapProvider.supports_server_drafts is True
    assert ImapProvider.supports_attachments is True
    assert ImapProvider.supports_reply_detection is True


def test_the_password_is_never_in_a_repr_or_an_error() -> None:
    account = ImapAccount("imap.example.com", 993, "saga@example.com", "hemligt-lösen")
    assert "hemligt" not in repr(account)
    assert "hemligt" not in str(ImapError("auth_failed"))


# --- parsing ---------------------------------------------------------------------------------


def test_list_answers_are_parsed_and_decoded() -> None:
    folders = parse_list(
        [
            b'(\\HasNoChildren) "." INBOX',
            b'(\\HasNoChildren \\Drafts) "." "Utkast"',
            b'(\\HasNoChildren) "." "Skr&AOQ-ppost"',
            b'(\\Noselect \\HasChildren) "/" "[Gmail]"',
            b'(\\HasNoChildren) NIL "Quoted \\"name\\""',
            (b'(\\HasNoChildren \\Sent) "/" {15}', b"Skickade objekt"),
            None,
            b"garbage",
        ]
    )
    assert [f.name for f in folders] == [
        "INBOX",
        "Utkast",
        "Skräppost",
        "[Gmail]",
        'Quoted "name"',
        "Skickade objekt",
    ]
    assert folders[2].raw == "Skr&AOQ-ppost"
    assert folders[3].selectable is False and folders[4].delimiter is None
    assert pick_drafts(folders) == folders[1]
    assert pick_sent(folders) == folders[5]
    assert by_name(folders, "Skräppost") == folders[2]
    assert by_name(folders, "[Gmail]") is None  # \Noselect


def test_folders_fall_back_to_the_usual_names() -> None:
    names = [Folder(raw=n, name=n) for n in ("INBOX", "INBOX.Drafts", "Skickat", "Papperskorg")]
    assert pick_drafts(names) == names[1]
    assert pick_sent(names) == names[2]
    assert pick_drafts([Folder("INBOX", "INBOX")]) is None


def test_fetch_answers_give_uid_flags_date_and_the_header_block() -> None:
    header = b"From: =?utf-8?q?=C3=85sa?= <asa@example.com>\r\nSubject: Hej\r\n\r\n"
    found = parse_fetch(
        [
            (
                b'7 (UID 42 FLAGS (\\Seen \\Draft) INTERNALDATE "01-Dec-2026 10:00:00 +0100"'
                b" BODY[HEADER.FIELDS (FROM SUBJECT)] {60}",
                header,
            ),
            b")",
            (b"8 (UID 43 BODY[HEADER.FIELDS (FROM)] {2}", b"\r\n"),
            b' FLAGS (\\Seen) INTERNALDATE "02-Dec-2026 08:30:00 +0000")',
        ]
    )
    assert [f.uid for f in found] == [42, 43]
    assert found[0].flags == ("\\Seen", "\\Draft") and found[0].header == header
    assert found[0].internal_date == datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    assert found[1].flags == ("\\Seen",)


def test_search_dates_use_english_months_whatever_the_locale() -> None:
    assert search_date(datetime(2026, 5, 3).date()) == "03-May-2026"


def _fetched(header: str, flags: tuple[str, ...] = ("\\Seen",)) -> FetchedHeaders:
    return FetchedHeaders(
        uid=5,
        flags=flags,
        internal_date=datetime(2026, 12, 2, 8, 0, tzinfo=UTC),
        header=header.replace("\n", "\r\n").encode(),
    )


def test_headers_become_a_provider_message_without_a_body() -> None:
    message = to_provider_message(
        "inbox",
        77,
        _fetched(
            "From: =?utf-8?q?=C3=85sa_=C3=96berg?= <Asa.Oberg@Example.com>\n"
            "To: saga@example.com\n"
            "Subject: =?utf-8?q?SV=3A_V=C3=A4lkommen?=\n"
            "Date: Tue, 01 Dec 2026 10:00:00 +0100\n"
            "Message-ID: <svar.1@example.com>\n"
            "In-Reply-To: <utkast.1@example.com>\n"
            "References: <rot.1@example.com> <utkast.1@example.com>\n"
            "Auto-Submitted: auto-replied\n"
            "Content-Type: multipart/mixed; boundary=x\n\n"
        ),
    )
    assert message.provider_message_id == "imap:inbox:<svar.1@example.com>"
    assert message.internet_message_id == "<svar.1@example.com>"
    assert message.conversation_id == "<rot.1@example.com>"
    assert message.from_ == Address("asa.oberg@example.com", "Åsa Öberg")
    assert message.subject == "SV: Välkommen"
    assert message.sent_at == datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    assert message.headers["Auto-Submitted"] == "auto-replied"
    assert message.has_attachments is True and message.is_draft is False
    assert message.body_text is None and message.body_preview == ""


def test_a_message_without_message_id_is_named_by_its_uid() -> None:
    message = to_provider_message("sentitems", 9, _fetched("To: asa@example.com\n\n", ("\\Draft",)))
    assert message.provider_message_id == "imap:sentitems:9:5"
    assert message.conversation_id is None and message.is_draft is True


# --- the draft ------------------------------------------------------------------------------


def test_the_draft_is_a_whole_utf8_message_with_the_correlation_header() -> None:
    message_id = new_message_id("saga@exempel.example")
    draft = build_draft_message(
        from_=Address("saga@exempel.example", "Saga Ström"),
        to=[Address("asa@example.com", "Åsa Öberg")],
        cc=[Address("bertil@example.com")],
        subject="Hej  Åsa,\nvälkommen",
        body_text="Hej Åsa!\n\nVälkommen.",
        body_html="<p>Hej Åsa!</p>",
        draft_id="0b9a3f0e-1111-2222-3333-444455556666",
        message_id=message_id,
        date=datetime(2026, 12, 1, 9, 0, tzinfo=UTC),
        attachments=[DraftAttachment("Offert Ö.pdf", "application/pdf", b"%PDF-1.4")],
    )
    raw = draft.as_bytes()
    assert raw.isascii()  # encoded headers, quoted-printable and base64 bodies
    parsed = message_from_bytes(raw, policy=policy.default)
    assert parsed["Subject"] == "Hej Åsa, välkommen"
    assert parsed["From"].addresses[0].display_name == "Saga Ström"
    assert parsed["X-Algamo-CRM-Draft-Id"] == "0b9a3f0e-1111-2222-3333-444455556666"
    # A long Message-ID may be folded onto its own line: the same id either way.
    assert parsed["Message-ID"].strip() == message_id
    assert message_id.endswith("@exempel.example>")
    assert "Bcc" not in parsed
    (attachment,) = list(parsed.iter_attachments())
    assert attachment.get_filename() == "Offert Ö.pdf"
    body = parsed.get_body(("plain",))
    assert body is not None and "Välkommen." in body.get_content()


# --- where it connects, and how it says what went wrong --------------------------------------


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "10.0.0.8", "imap.internal"])
def test_private_and_local_hosts_are_refused(host: str) -> None:
    settings = get_settings().model_copy(update={"imap_allow_private_hosts": False})
    with pytest.raises(ImapError) as raised:
        asyncio.run(client.resolve(host, 993, settings))
    assert raised.value.code == "private_address"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("IMAP.Example.COM.", "imap.example.com"),
        (" imap.exempel.example ", "imap.exempel.example"),
        ("imap.räksmörgås.example", "imap.xn--rksmrgs-5wao1o.example"),
        ("192.0.2.10", "192.0.2.10"),
    ],
)
def test_host_names_are_normalized(value: str, expected: str) -> None:
    assert normalize_host(value) == expected


@pytest.mark.parametrize(
    "value",
    ["", "https://imap.example.com", "imap.example.com:993", "user@imap.example.com", "a b"],
)
def test_urls_and_ports_are_not_host_names(value: str) -> None:
    with pytest.raises(ApiError) as raised:
        normalize_host(value)
    assert raised.value.details == {"field": "host", "reason": "invalid"}


def test_connect_errors_are_codes_with_the_port_when_it_matters() -> None:
    unreachable = connect_error(ImapError("timeout"), 993)
    assert (unreachable.code, unreachable.details) == ("imap_unreachable", {"port": 993})
    assert connect_error(ImapError("auth_failed"), 993).code == "imap_auth_failed"
    assert connect_error(ImapError("tls_failed"), 993).code == "imap_tls_failed"


def test_a_failing_folder_backs_off_up_to_six_hours() -> None:
    assert backoff(1) == timedelta(minutes=5)
    assert backoff(3) == timedelta(minutes=20)
    assert backoff(50) == timedelta(hours=6)


@pytest.mark.parametrize(
    ("variable", "value"),
    [("IMAP_ALLOW_PRIVATE_HOSTS", "true"), ("IMAP_PINNED_CERT_FILE", "/tmp/greenmail.pem")],  # noqa: S108
)
def test_the_test_server_settings_are_refused_in_production(
    monkeypatch: pytest.MonkeyPatch, variable: str, value: str
) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "true")
    monkeypatch.setenv(variable, value)
    with pytest.raises(ValidationError, match=variable):
        Settings()
