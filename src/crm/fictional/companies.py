"""Clearly made-up company names ("Demo …", "Exempel …"), never real ones."""

import random

from crm.fictional.emails import transliterate

PREFIXES = ("Demo", "Exempel", "Test", "Fiktiva")
WORDS = (
    "Norrgrossisten", "Fjällbyrån", "Skärgårdsdata", "Älvdalens Konsult", "Ödemarks Logistik",
    "Bergslagens Mekaniska", "Sjöstadens Redovisning", "Kustbyggarna", "Mälardalens IT",
    "Åsens Trä", "Lövångers Event", "Höglandets Media", "Vänerns Fastigheter", "Granskogen",
)  # fmt: skip
SUFFIXES = ("AB", "AB", "AB", "HB", "& Co AB", "Ekonomisk förening")
_LEGAL_FORMS = {"ab", "hb", "co", "&", "ekonomisk", "forening"}


def company_name(rng: random.Random) -> str:
    return f"{rng.choice(PREFIXES)} {rng.choice(WORDS)} {rng.choice(SUFFIXES)}"


def company_domain(name: str) -> str:
    """`Demo Norrgrossisten AB` -> `demo-norrgrossisten.example` (always reserved)."""
    words = [w for w in transliterate(name).split() if w not in _LEGAL_FORMS and w.isalnum()]
    return "-".join(words[:3]) + ".example"
