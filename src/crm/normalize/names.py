"""Person names (#53): split a full name ("Svensson, Anna" -> Anna / Svensson), keep
particles (von, af, de, van der) with the last name, re-case only all-caps or all-lower
input ("McDonald" and "af Klint" stay as they are), and a comparison key.

Company names are not normalized here: import, dedupe and quick-add use the duplicate
check's normalization (#42) so every path agrees.
"""

import unicodedata
from dataclasses import dataclass

from crm.normalize.text import clean

PARTICLES = frozenset(
    {
        "von",
        "af",
        "av",
        "de",
        "del",
        "della",
        "di",
        "da",
        "van",
        "der",
        "den",
        "la",
        "le",
        "du",
        "ter",
        "ten",
        "zu",
    }
)

# Legal suffixes as data, for the signature parser (#65).
LEGAL_SUFFIXES: tuple[str, ...] = (
    "AB",
    "Aktiebolag",
    "(publ)",
    "HB",
    "KB",
    "Ek. för.",
    "Ekonomisk förening",
    "Ltd",
    "GmbH",
    "Oy",
    "AS",
    "ApS",
)


@dataclass(frozen=True)
class PersonName:
    first: str | None
    last: str | None


def _recase(word: str) -> str:
    if word.lower() in PARTICLES:
        return word.lower()
    return "-".join(part[:1].title() + part[1:].lower() for part in word.split("-"))


def tidy_name(value: str) -> str:
    """Re-case only names typed in all caps or all lower case. Repeated until stable: a
    few letters change length or case class when re-cased (ß -> SS), and normalizing a
    normalized name must change nothing."""
    text = clean(value)
    for _ in range(4):
        if not text or not (text.isupper() or text.islower()):
            break
        recased = " ".join(_recase(word) for word in text.split(" "))
        if recased == text:
            break
        text = recased
    return text


def split_full_name(value: str | None) -> PersonName:
    if value is None or not clean(value):
        return PersonName(None, None)
    text = clean(value)
    if "," in text:
        last, _, first = text.partition(",")
        return PersonName(tidy_name(first) or None, tidy_name(last) or None)
    words = tidy_name(text).split(" ")
    if len(words) == 1:
        return PersonName(words[0], None)
    # The last name starts at the first particle after the first word, else it is the last word.
    start = next(
        (i for i, word in enumerate(words[1:], start=1) if word.lower() in PARTICLES),
        len(words) - 1,
    )
    return PersonName(" ".join(words[:start]), " ".join(words[start:]))


def _fold(text: str) -> str:
    # Compatibility forms first (a mathematical A is an A), then case, then once more:
    # folding can produce characters that decompose further.
    folded = unicodedata.normalize("NFKD", unicodedata.normalize("NFKD", text).casefold())
    stripped = "".join(ch for ch in folded if not unicodedata.combining(ch))
    return "".join(ch if ch.isalnum() else " " for ch in stripped)


def person_name_key(first: str | None, last: str | None) -> str:
    """Case-folded, accents stripped, punctuation and spacing normalized: "Åsa Öberg" and
    "asa  oberg" give the same key (#63 adds the matching SQL function)."""
    return " ".join(_fold(f"{first or ''} {last or ''}").split())
