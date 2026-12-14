"""IMAP modified UTF-7 folder names (RFC 3501 5.1.3, #126): what the member sees in their
mail program ("Skräppost", "Skickade objekt") against what the server lists."""

import pytest

from crm.mail.imap import utf7


@pytest.mark.parametrize(
    ("decoded", "encoded"),
    [
        ("INBOX", "INBOX"),
        ("Skräppost", "Skr&AOQ-ppost"),
        ("Utkast", "Utkast"),
        ("Skickade objekt", "Skickade objekt"),
        ("Borttagna objekt", "Borttagna objekt"),
        ("Å & Ö", "&AMU- &- &ANY-"),
        ("Gärna & gärna", "G&AOQ-rna &- g&AOQ-rna"),
        ("INBOX.Företag/Kunder", "INBOX.F&APY-retag/Kunder"),
        ("日本語", "&ZeVnLIqe-"),
        ("Möte 😀", "M&APY-te &2D3eAA-"),
        ("&", "&-"),
        ("", ""),
    ],
)
def test_round_trip(decoded: str, encoded: str) -> None:
    assert utf7.encode(decoded) == encoded
    assert utf7.decode(encoded) == decoded


def test_a_malformed_name_is_shown_as_the_server_sent_it() -> None:
    # Not valid modified base64 and never closed: shown raw, never an exception.
    assert utf7.decode("Skr&AOQ") == "Skr&AOQ"
    assert utf7.decode("Trasig &***-") == "Trasig &***-"


def test_plain_ascii_is_untouched() -> None:
    name = "Archive/2026 (old) ~ tilde"
    assert utf7.encode(name) == name
    assert utf7.decode(name) == name
