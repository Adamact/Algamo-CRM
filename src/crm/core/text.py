"""Text normalization shared by storage and lookup."""

import unicodedata


def normalize_email(value: str) -> str:
    """Canonical form of an email address: NFC, trimmed, lower-cased (Unicode-aware).

    Applied before storing and before looking up, so `Åsa@X.test` and ` åsa@x.test`
    are the same address. `str.lower()` (not `casefold()`) keeps characters like ß intact.
    """
    return unicodedata.normalize("NFC", value).strip().lower()


def initials(name: str) -> str:
    """ "Anna Berg" -> "AB", "Älgamo" -> "ÄL", "" -> "?" (like the frontend Avatar)."""
    words = name.split()
    if not words:
        return "?"
    if len(words) == 1:
        return words[0][:2].upper()
    return (words[0][0] + words[1][0]).upper()
