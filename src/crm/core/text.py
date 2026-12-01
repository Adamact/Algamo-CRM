"""Text normalization shared by storage and lookup."""

import unicodedata


def normalize_email(value: str) -> str:
    """Canonical form of an email address: NFC, trimmed, lower-cased (Unicode-aware).

    Applied before storing and before looking up, so `Åsa@X.test` and ` åsa@x.test`
    are the same address. `str.lower()` (not `casefold()`) keeps characters like ß intact.
    """
    return unicodedata.normalize("NFC", value).strip().lower()


# Characters that never appear in an address we accept: whitespace, control characters and
# the separators that make a mail client read one value as several recipients or a header.
_EMAIL_FORBIDDEN = frozenset(' \t\r\n,;:<>()[]\\"')


def is_email_address(value: str) -> bool:
    """Whether `value` is one plausible email address (at most 254 characters, as in
    RFC 5321). Deliberately strict: no quoted local parts, no display names, no lists."""
    if len(value) > 254 or value.count("@") != 1:
        return False
    if any(c in _EMAIL_FORBIDDEN or c.isspace() or not c.isprintable() for c in value):
        return False
    local, _, domain = value.partition("@")
    labels = domain.split(".")
    return 0 < len(local) <= 64 and len(labels) >= 2 and all(labels)


def initials(name: str) -> str:
    """ "Anna Berg" -> "AB", "Älgamo" -> "ÄL", "" -> "?" (like the frontend Avatar)."""
    words = name.split()
    if not words:
        return "?"
    if len(words) == 1:
        return words[0][:2].upper()
    return (words[0][0] + words[1][0]).upper()
