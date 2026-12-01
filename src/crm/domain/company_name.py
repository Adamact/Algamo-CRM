"""Company names for duplicate detection (#42): the Python mirror of the SQL function
`f_normalize_company_name` (migration duplicate_detection). Both must give the same
result; tests/integration/kunder/test_duplicates.py compares them name by name.

    normalize_company_name("Exempel-Bygg i Sverige AB")  # "exempel bygg"
    normalize_company_name("Åkesson Trä AB")             # "akesson tra"

Steps: lowercase and unaccent; every run of characters other than a-z and 0-9 becomes one
space; the phrases `i sverige`, `ek for` (from "ek. för."), `ekonomisk forening` and the
words `ab`, `aktiebolag`, `publ`, `hb`, `kb`, `handelsbolag`, `sverige`, `sweden`,
`group`, `koncern` are removed; whitespace is collapsed.
"""

import re
import unicodedata

# What Postgres' unaccent rules do and NFKD does not.
_TRANSLITERATE = str.maketrans(
    {"ø": "o", "æ": "ae", "ß": "ss", "đ": "d", "ł": "l", "œ": "oe", "þ": "th", "ð": "d"}
)
_NON_ALNUM = re.compile(r"[^a-z0-9]+")
PHRASES = ("i sverige", "ek for", "ekonomisk forening")
WORDS = (
    "ab",
    "aktiebolag",
    "publ",
    "hb",
    "kb",
    "handelsbolag",
    "sverige",
    "sweden",
    "group",
    "koncern",
)
_PHRASES = re.compile(r"\b(?:" + "|".join(p.replace(" ", " +") for p in PHRASES) + r")\b")
_WORDS = re.compile(r"\b(?:" + "|".join(WORDS) + r")\b")
_SPACES = re.compile(r" +")

# pg_trgm similarity at or above which two normalized names count as alike (a `soft`
# duplicate). The same value is set per query in crm.kunder.duplicates.
NAME_SIMILARITY = 0.55


def unaccent(text: str) -> str:
    text = text.lower().translate(_TRANSLITERATE)
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def normalize_company_name(name: str | None) -> str:
    if not name:
        return ""
    text = " " + _NON_ALNUM.sub(" ", unaccent(name)) + " "
    text = _PHRASES.sub(" ", text)
    text = _WORDS.sub(" ", text)
    return _SPACES.sub(" ", text).strip()
