"""Email addresses on reserved domains only (RFC 2606 / RFC 6761)."""

import re
import unicodedata

RESERVED_DOMAINS = ("example.com", "example.org", "example.net")
RESERVED_SUFFIXES = (".example", ".test", ".invalid")

_TRANSLITERATION = str.maketrans(
    {"å": "a", "ä": "a", "ö": "o", "é": "e", "ü": "u", "æ": "ae", "ø": "o"}
)
_LOCAL_RE = re.compile(r"[^a-z0-9.]+")


def is_reserved_domain(domain: str) -> bool:
    domain = domain.lower().rstrip(".")
    if domain in RESERVED_DOMAINS or domain.endswith(RESERVED_SUFFIXES):
        return True
    return any(domain.endswith("." + reserved) for reserved in RESERVED_DOMAINS)


def transliterate(text: str) -> str:
    """`Åsa Öhman` -> `asa ohman`: lower case, å/ä -> a, ö -> o, é -> e, other accents
    stripped, ASCII only."""
    text = text.lower().translate(_TRANSLITERATION)
    decomposed = unicodedata.normalize("NFKD", text)
    return decomposed.encode("ascii", "ignore").decode("ascii")


def email_for(first: str, last: str, domain: str) -> str:
    """`asa.ohman@norrgrossisten.example`. Raises ValueError for a non-reserved domain."""
    if not is_reserved_domain(domain):
        raise ValueError(f"not a reserved domain: {domain!r}")
    local = _LOCAL_RE.sub(".", transliterate(f"{first}.{last}"))
    local = re.sub(r"\.{2,}", ".", local).strip(".")
    return f"{local}@{domain.lower()}"
