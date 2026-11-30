"""Swedish-looking person names. At least 30 % contain å, ä or ö (tested over 10 000), so
encoding, collation and search are exercised everywhere names appear."""

import random

# Common Swedish first and last names; the "_SV" lists all contain å, ä or ö.
FIRST_NAMES = (
    "Anna", "Erik", "Maria", "Lars", "Karin", "Anders", "Eva", "Johan", "Sara", "Per",
    "Lena", "Mikael", "Emma", "Fredrik", "Ida", "Henrik", "Linnea", "Oskar", "Elin", "Magnus",
)  # fmt: skip
FIRST_NAMES_SV = (
    "Åsa", "Jörgen", "Märta", "Björn", "Göran", "Sölve", "Åke", "Mårten", "Gösta", "Måns",
    "Pär", "Jöns", "Sören", "Märit", "Lövisa", "Örjan", "Ståle", "Görel", "Hjördis", "Tövo",
)  # fmt: skip
LAST_NAMES = (
    "Andersson", "Johansson", "Karlsson", "Nilsson", "Eriksson", "Larsson", "Olsson",
    "Persson", "Svensson", "Gustafsson", "Pettersson", "Jonsson", "Lindberg", "Lindqvist",
)  # fmt: skip
LAST_NAMES_SV = (
    "Öhman", "Älvström", "Ekström", "Sjöström", "Åberg", "Söderberg", "Björk", "Strömqvist",
    "Hägglund", "Lövgren", "Nordström", "Bäckman", "Åkesson", "Höglund", "Sandström",
)  # fmt: skip

_SWEDISH_LETTERS = frozenset("åäöÅÄÖ")


def has_swedish_letter(text: str) -> bool:
    return any(ch in _SWEDISH_LETTERS for ch in text)


def person_name(rng: random.Random) -> tuple[str, str]:
    """(first, last). Each part comes from its å/ä/ö list with probability 0.3, so about
    half of all names contain one."""
    first = rng.choice(FIRST_NAMES_SV if rng.random() < 0.3 else FIRST_NAMES)
    last = rng.choice(LAST_NAMES_SV if rng.random() < 0.3 else LAST_NAMES)
    return first, last
