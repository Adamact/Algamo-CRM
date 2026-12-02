"""`mailto:` links for prepared emails (#74, RFC 6068)."""

from urllib.parse import parse_qs, unquote, urlsplit

from crm.mail.mailto import MAX_LENGTH, build_mailto


def _parts(link: str) -> tuple[str, dict[str, list[str]]]:
    assert link.startswith("mailto:")
    split = urlsplit(link)
    return split.path, parse_qs(split.query, keep_blank_values=True, strict_parsing=True)


def test_swedish_characters_are_percent_encoded_as_utf8() -> None:
    link = build_mailto(["asa.oberg@example.com"], [], "Hej Åsa", "Välkommen till Örebro!")
    assert link is not None
    assert link.isascii()
    assert "subject=Hej%20%C3%85sa" in link
    _, query = _parts(link)
    assert query["subject"] == ["Hej Åsa"]
    assert query["body"] == ["Välkommen till Örebro!"]


def test_line_breaks_become_crlf() -> None:
    link = build_mailto(["asa.oberg@example.com"], [], "Hej", "Rad ett\nRad två\r\nRad tre\rSlut")
    assert link is not None
    assert link.count("%0D%0A") == 3
    assert "%0A%0A" not in link and "%0D%0D" not in link
    assert unquote(link.split("body=")[1]) == "Rad ett\r\nRad två\r\nRad tre\r\nSlut"


def test_ampersand_and_question_mark_in_the_body_stay_in_the_body() -> None:
    body = "Pris & villkor? Se https://exempel.example/?a=1&b=2"
    link = build_mailto(["asa.oberg@example.com"], [], "Fråga?", body)
    assert link is not None
    assert link.count("?") == 1 and link.count("&") == 1
    _, query = _parts(link)
    assert query == {"subject": ["Fråga?"], "body": [body]}


def test_a_plus_in_an_address_is_encoded() -> None:
    link = build_mailto(["asa+crm@example.com"], [], "Hej", "Hej")
    assert link is not None
    recipient, _ = _parts(link)
    assert recipient == "asa%2Bcrm@example.com"
    assert unquote(recipient) == "asa+crm@example.com"


def test_several_recipients_and_cc() -> None:
    link = build_mailto(
        ["asa.oberg@example.com", "bertil.bok@example.com"],
        ["cecilia@example.com", "david+x@example.com"],
        "Hej",
        "Hej",
    )
    assert link is not None
    recipient, query = _parts(link)
    assert recipient == "asa.oberg@example.com,bertil.bok@example.com"
    assert query["cc"] == ["cecilia@example.com,david+x@example.com"]
    assert link.index("cc=") < link.index("subject=") < link.index("body=")


def test_no_cc_field_without_cc() -> None:
    link = build_mailto(["asa.oberg@example.com"], [], "Hej", "Hej")
    assert link is not None and "cc=" not in link


def test_a_link_over_the_limit_is_not_built() -> None:
    to = ["asa.oberg@example.com"]
    prefix = len(build_mailto(to, [], "Hej", "") or "")
    fits = "a" * (MAX_LENGTH - prefix)
    assert len(build_mailto(to, [], "Hej", fits) or "") == MAX_LENGTH
    assert build_mailto(to, [], "Hej", fits + "a") is None
    # Encoding counts: 600 "å" are 3 600 characters in the link.
    assert build_mailto(to, [], "Hej", "å" * 600) is None
