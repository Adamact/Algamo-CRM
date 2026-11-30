"""Organization slugs: the short, URL-safe name of an organization (`algamo-software-ab`).

The database enforces the format (`organizations_slug_format`); the reserved words are
refused here, because they collide with app routes.
"""

import re
import unicodedata

import psycopg
from psycopg.rows import DictRow

MAX_LENGTH = 40
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,38}[a-z0-9]$")
RESERVED = frozenset({"admin", "api", "new", "ny", "invite", "login", "settings"})

# Letters that NFKD does not decompose into an ASCII base letter.
_TRANSLITERATE = str.maketrans(
    {"ø": "o", "Ø": "o", "æ": "ae", "Æ": "ae", "ß": "ss", "đ": "d", "Đ": "d", "ł": "l", "Ł": "l"}
)
_NON_ALNUM = re.compile(r"[^a-z0-9]+")


class InvalidSlug(ValueError):
    """`code` is an API error code: `slug_invalid` or `slug_reserved`."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def slugify(name: str) -> str:
    """`Älgamo Software AB` -> `algamo-software-ab`, `Örebro Bygg & Mark` -> `orebro-bygg-mark`.

    Can return a string that is too short or reserved; `unique_slug` deals with that.
    """
    text = unicodedata.normalize("NFKD", name.translate(_TRANSLITERATE))
    text = "".join(char for char in text if not unicodedata.combining(char)).lower()
    slug = _NON_ALNUM.sub("-", text).strip("-")
    return slug[:MAX_LENGTH].rstrip("-")


def validate_slug(slug: str) -> None:
    """Raise InvalidSlug unless 3-40 lower-case ASCII letters, digits and inner hyphens,
    and not a reserved word."""
    if not SLUG_RE.fullmatch(slug):
        raise InvalidSlug("slug_invalid")
    if slug in RESERVED:
        raise InvalidSlug("slug_reserved")


def _base(name: str) -> str:
    slug = slugify(name)
    if len(slug) < 3:
        slug = f"{slug}-org" if slug else "org"
    if slug in RESERVED:
        slug = f"{slug}-org"
    return slug


async def unique_slug(conn: psycopg.AsyncConnection[DictRow], name: str) -> str:
    """A valid slug for `name` that no organization uses yet: `algamo`, then `algamo-2`, …

    Asks `crm_slug_exists()` (SECURITY DEFINER), because row-level security hides other
    organizations from crm_app. The unique constraint still decides a race between two
    simultaneous creations.
    """
    base = _base(name)
    candidate = base
    suffix = 1
    while True:
        validate_slug(candidate)
        cur = await conn.execute("select crm_slug_exists(%s) as taken", (candidate,))
        row = await cur.fetchone()
        if row is None or not row["taken"]:
            return candidate
        suffix += 1
        tail = f"-{suffix}"
        candidate = f"{base[: MAX_LENGTH - len(tail)].rstrip('-')}{tail}"
