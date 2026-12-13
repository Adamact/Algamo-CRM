"""The Gmail compose-window URL (#124, crm.mail.google.compose). Google does not document
`view=cm`, so the builder is pinned down here and can be swapped alone."""

from urllib.parse import parse_qs, urlsplit

import pytest

from crm.mail.google.compose import (
    MAX_LENGTH,
    GmailComposeProvider,
    build_gmail_compose_url,
    html_to_text,
)
from crm.mail.provider import Address, ComposeUrl, ComposeUrlProvider, DraftInput
from crm.mail.registry import get_compose_provider, registered_compose_providers


def _query(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query, keep_blank_values=True).items()}


def test_the_url_has_every_field_in_order() -> None:
    url = build_gmail_compose_url(
        to=["anna.testsson@example.com"],
        cc=["bo.exempel@example.com"],
        subject="Hej",
        body="Rad ett",
        authuser="kim.medlem@example.com",
    )
    assert url == (
        "https://mail.google.com/mail/?view=cm"
        "&authuser=kim.medlem%40example.com"
        "&to=anna.testsson%40example.com"
        "&cc=bo.exempel%40example.com"
        "&su=Hej"
        "&body=Rad%20ett"
    )


def test_swedish_letters_are_utf8_percent_encoded() -> None:
    url = build_gmail_compose_url(to=["a@example.com"], subject="Åsa på möte", body="å ä ö Å Ä Ö")
    assert "su=%C3%85sa%20p%C3%A5%20m%C3%B6te" in url
    assert "body=%C3%A5%20%C3%A4%20%C3%B6%20%C3%85%20%C3%84%20%C3%96" in url
    assert _query(url)["body"] == "å ä ö Å Ä Ö"


def test_line_breaks_survive_as_newlines() -> None:
    url = build_gmail_compose_url(
        to=["a@example.com"], subject="S", body="Hej Anna,\r\n\r\nVänliga hälsningar\rKim"
    )
    assert "%0A%0A" in url and "%0D" not in url
    assert _query(url)["body"] == "Hej Anna,\n\nVänliga hälsningar\nKim"


def test_reserved_characters_cannot_inject_parameters() -> None:
    url = build_gmail_compose_url(
        to=["a+tag@example.com"], subject="Q&A = 100% #1?", body="a&body=evil"
    )
    query = _query(url)
    assert query["su"] == "Q&A = 100% #1?"
    assert query["body"] == "a&body=evil"
    assert query["to"] == "a+tag@example.com"
    assert set(query) == {"view", "to", "su", "body"}


def test_several_recipients_are_one_comma_separated_value() -> None:
    url = build_gmail_compose_url(to=["a@example.com", "b@example.com"], subject="S", body="B")
    assert "to=a%40example.com%2Cb%40example.com" in url
    assert _query(url)["to"] == "a@example.com,b@example.com"


def test_without_authuser_or_cc_they_are_left_out() -> None:
    query = _query(build_gmail_compose_url(to=["a@example.com"], subject="S", body="B"))
    assert "authuser" not in query and "cc" not in query


def _draft(
    body: str,
    *,
    html: str = "",
    cc: tuple[Address, ...] = (),
    to: tuple[Address, ...] = (Address("anna.testsson@example.com", "Anna Testsson"),),
    subject: str = "Uppföljning",
) -> DraftInput:
    return DraftInput(to=to, cc=cc, subject=subject, body_html=html, body_text=body)


def _addresses(prefix: str, count: int) -> tuple[Address, ...]:
    # Fictional and long, so that 20 of them alone come close to the limit.
    return tuple(
        Address(f"{prefix}.mottagare.nummer.{n:02d}.fiktiv@exempel-foretaget.example.se")
        for n in range(count)
    )


def test_the_provider_has_no_mailbox_capabilities_and_no_send() -> None:
    provider = GmailComposeProvider()
    assert isinstance(provider, ComposeUrlProvider)
    assert provider.id == "google"
    assert provider.supports_server_drafts is False
    assert provider.supports_attachments is False
    assert provider.supports_reply_detection is False
    assert [name for name in dir(provider) if "send" in name.lower()] == []


def test_the_provider_is_registered_and_cannot_send() -> None:
    assert isinstance(get_compose_provider("google"), GmailComposeProvider)
    for provider_id, factory in registered_compose_providers().items():
        assert [n for n in dir(type(factory())) if "send" in n.lower()] == [], provider_id


def test_create_draft_returns_a_compose_url_with_the_body() -> None:
    result = GmailComposeProvider().create_draft(
        _draft("Hej Anna,\n\nTack för senast."), account_email="kim@example.com"
    )
    assert isinstance(result, ComposeUrl)
    assert result.kind == "compose_url" and result.body_in_url is True
    query = _query(result.url)
    assert query["to"] == "anna.testsson@example.com"
    assert query["authuser"] == "kim@example.com"
    assert query["su"] == "Uppföljning"
    assert query["body"] == "Hej Anna,\n\nTack för senast."


def test_a_long_text_falls_back_to_recipients_and_subject_only() -> None:
    body = "Lång text med åäö. " * 200
    cc = (Address("bo.exempel@example.com"),)
    result = GmailComposeProvider().create_draft(_draft(body, cc=cc), account_email=None)
    assert result.body_in_url is False
    assert len(result.url) <= MAX_LENGTH
    query = _query(result.url)
    # Cc stays in the link: only the text is left out.
    assert set(query) == {"view", "to", "cc", "su"}
    assert query["to"] == "anna.testsson@example.com"
    assert query["cc"] == "bo.exempel@example.com"
    assert result.subject_in_url is True
    assert result.missing_recipients == ()


def test_cc_that_does_not_fit_is_reported_not_dropped_silently() -> None:
    to, cc = _addresses("till", 10), _addresses("kopia", 10)
    subject = "Offert för vårens projekt - åäö " * 11
    draft = _draft("Lång text med åäö. " * 200, to=to, cc=cc, subject=subject)
    result = GmailComposeProvider().create_draft(draft, account_email="kim@example.com")

    assert len(result.url) <= MAX_LENGTH
    assert result.body_in_url is False and result.subject_in_url is True
    query = _query(result.url)
    assert query["to"].split(",") == [a.address for a in to]
    assert query["su"] == subject
    in_link = query["cc"].split(",") if "cc" in query else []
    # Every Cc recipient is either in the link or reported, in order, never both.
    assert [*in_link, *result.missing_recipients] == [a.address for a in cc]
    assert result.missing_recipients


def test_twenty_recipients_and_a_long_subject_still_fit_and_say_what_is_missing() -> None:
    to = _addresses("till", 20)
    subject = "Å" * 200  # 1 200 characters encoded
    draft = _draft("Hej " * 500, to=to, subject=subject)
    result = GmailComposeProvider().create_draft(draft, account_email="kim@example.com")

    assert len(result.url) <= MAX_LENGTH
    assert result.body_in_url is False
    assert result.subject_in_url is False
    query = _query(result.url)
    assert "su" not in query or query["su"] == ""
    in_link = query["to"].split(",")
    assert in_link and [*in_link, *result.missing_recipients] == [a.address for a in to]


def test_recipients_alone_too_long_keep_the_first_ones() -> None:
    to = tuple(Address(f"{'x' * 60}.{n:02d}@{'langt-domannamn-' * 3}example.se") for n in range(20))
    result = GmailComposeProvider().create_draft(_draft("kort", to=to), account_email=None)

    assert len(result.url) <= MAX_LENGTH
    in_link = _query(result.url)["to"].split(",")
    assert 0 < len(in_link) < 20
    assert [*in_link, *result.missing_recipients] == [a.address for a in to]


def test_the_limit_is_the_encoded_length() -> None:
    # 1 800 characters of plain ASCII fit nowhere near once the URL is built around them,
    # and 300 Swedish letters are 1 800 characters encoded.
    assert GmailComposeProvider().create_draft(_draft("å" * 300)).body_in_url is False
    assert GmailComposeProvider().create_draft(_draft("a" * 300)).body_in_url is True


def test_an_html_template_becomes_plain_text_with_line_breaks() -> None:
    result = GmailComposeProvider().create_draft(
        _draft(
            "",
            html=(
                "<p>Hej <b>Anna</b>,</p><p>Rad ett<br>Rad två &amp; tre</p>"
                '<ul><li>Punkt</li></ul><p><a href="https://example.com/x">Läs mer</a></p>'
            ),
        )
    )
    assert _query(result.url)["body"] == (
        "Hej Anna,\n\nRad ett\nRad två & tre\n\n- Punkt\n\nLäs mer (https://example.com/x)"
    )


@pytest.mark.parametrize(
    ("markup", "text"),
    [
        ("<p>a</p><p>b</p>", "a\n\nb"),
        ("a<br/>b<br>c", "a\nb\nc"),
        ("<style>p{}</style><p>x</p>", "x"),
        ('<a href="https://example.com">https://example.com</a>', "https://example.com"),
        ("<div>  many   spaces </div>", "many spaces"),
    ],
)
def test_html_to_text(markup: str, text: str) -> None:
    assert html_to_text(markup) == text
