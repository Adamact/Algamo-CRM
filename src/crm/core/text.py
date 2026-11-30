"""Text normalization shared by storage and lookup."""

import unicodedata


def normalize_email(value: str) -> str:
    """Canonical form of an email address: NFC, trimmed, lower-cased (Unicode-aware).

    Applied before storing and before looking up, so `Åsa@X.test` and ` åsa@x.test`
    are the same address. `str.lower()` (not `casefold()`) keeps characters like ß intact.
    """
    return unicodedata.normalize("NFC", value).strip().lower()
