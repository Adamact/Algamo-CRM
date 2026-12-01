"""Stable snake_case keys for rows an admin creates by name (#46): a new stage's `key`,
a new select option's `value`. The key is made once from the first name and never
changes, so renaming the row later leaves stored values alone.

    unique_key("Möte bokat", taken={"meeting_booked"}, fallback="stage")  # "mote_bokat"
"""

from collections.abc import Collection

from crm.tenant.slug import slugify

MAX_LENGTH = 50


def unique_key(name: str, *, taken: Collection[str], fallback: str) -> str:
    """`name` as snake_case ASCII starting with a letter, with `_2`, `_3`, … if taken."""
    base = slugify(name).replace("-", "_")[:MAX_LENGTH].rstrip("_")
    if not base or not base[0].isalpha():
        base = f"{fallback}_{base}".rstrip("_") if base else fallback
    key = base
    n = 2
    while key in taken:
        key = f"{base}_{n}"
        n += 1
    return key
