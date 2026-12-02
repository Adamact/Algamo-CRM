"""The .eml file of a prepared email (#74): built with the standard library, opened by
the person's own mail client as an unsent draft."""

import email
from email import policy
from pathlib import Path

from crm.mail.mime import DRAFT_ID_HEADER, build_mime_message, eml_filename
from crm.mail.provider import Address
from crm.mail.templates.render import text_to_html

SNAPSHOT = Path(__file__).resolve().parents[1] / "fixtures" / "mail" / "utkast.eml"
DRAFT_ID = "0b0f3c5e-8d1a-4a52-9c1e-5f2a7d3e4b10"
SUBJECT = "Hej Åsa, välkommen till Örebro!"
BODY = "Hej Åsa, välkommen till Örebro!\n\nVänliga hälsningar\nKarin Söderberg"


def _eml() -> bytes:
    return build_mime_message(
        to=[Address("asa.oberg@example.com", "Åsa Öberg")],
        cc=[Address("bertil.bok@example.com", "Bertil Bok")],
        subject=SUBJECT,
        body_text=BODY,
        body_html=text_to_html(BODY),
        draft_id=DRAFT_ID,
    ).as_bytes()


def test_the_file_matches_the_snapshot() -> None:
    # Git may check the fixture out with either line ending; the file itself uses CRLF.
    expected = SNAPSHOT.read_bytes().replace(b"\r\n", b"\n")
    assert _eml().replace(b"\r\n", b"\n") == expected


def test_the_file_is_ascii_with_crlf_line_endings() -> None:
    raw = _eml()
    assert raw.isascii()
    assert b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b"")


def test_subject_and_body_round_trip_through_the_stdlib_parser() -> None:
    parsed = email.message_from_bytes(_eml(), policy=policy.default)
    assert parsed["Subject"] == SUBJECT
    assert parsed["X-Unsent"] == "1"
    assert parsed[DRAFT_ID_HEADER] == DRAFT_ID
    assert parsed["MIME-Version"] == "1.0"
    assert parsed["From"] is None and parsed["Date"] is None
    to = parsed["To"].addresses
    assert [(a.display_name, a.addr_spec) for a in to] == [("Åsa Öberg", "asa.oberg@example.com")]
    assert parsed["Cc"].addresses[0].addr_spec == "bertil.bok@example.com"

    assert parsed.get_content_type() == "multipart/alternative"
    plain = parsed.get_body(preferencelist=("plain",))
    html = parsed.get_body(preferencelist=("html",))
    assert plain is not None and html is not None
    for part in (plain, html):
        assert part.get_content_charset() == "utf-8"
        assert part["Content-Transfer-Encoding"] == "quoted-printable"
    assert plain.get_content().replace("\r\n", "\n").rstrip("\n") == BODY
    assert "<p>Hej Åsa, välkommen till Örebro!</p>" in html.get_content()


def test_non_ascii_headers_are_rfc2047_encoded() -> None:
    raw = _eml().decode("ascii")
    assert "=?utf-8?" in raw.split("Subject: ")[1].split("\r\n")[0]
    assert raw.count("MIME-Version: 1.0") == 1
    assert "=?utf-8?" in raw.split("To: ")[1].split("\r\n")[0]


def test_no_cc_header_without_cc() -> None:
    message = build_mime_message(
        to=[Address("asa.oberg@example.com")],
        subject="Hej",
        body_text="Hej",
        body_html="<p>Hej</p>",
        draft_id=DRAFT_ID,
    )
    assert message["Cc"] is None
    assert message["To"].addresses[0].display_name == ""


def test_a_line_break_in_the_subject_cannot_add_a_header() -> None:
    message = build_mime_message(
        to=[Address("asa.oberg@example.com")],
        subject="Hej\r\nBcc: annan@example.com",
        body_text="Hej",
        body_html="<p>Hej</p>",
        draft_id=DRAFT_ID,
    )
    parsed = email.message_from_bytes(message.as_bytes(), policy=policy.default)
    assert parsed["Bcc"] is None
    assert parsed["Subject"] == "Hej Bcc: annan@example.com"


def test_the_filename_is_an_ascii_slug() -> None:
    assert (
        eml_filename("Hej Åsa, välkommen till Örebro!")
        == "utkast-hej-asa-valkommen-till-orebro.eml"
    )
    assert eml_filename("!!!") == "utkast.eml"
    assert eml_filename('a"b/c\\d') == "utkast-a-b-c-d.eml"
    assert len(eml_filename("x" * 300)) == len("utkast-.eml") + 60
