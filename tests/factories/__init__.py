"""Typed factory functions for test data.

Pattern: one function per entity, keyword-only overrides, sensible fictional defaults, and
the created row returned as a dict. Inserts go through the connection the test hands in
(usually `app_conn`, so row-level security applies). Example, once tables exist:

    async def make_company(conn, *, organization_id, name="Exempel AB") -> dict:
        cur = await conn.execute(
            "insert into companies (organization_id, name) values (%s, %s) returning *",
            (organization_id, name),
        )
        return await cur.fetchone()

Only fictional data (R2), from the fictional-data library `crm.fictional` (also used by
the seeders, docs/seeding.md): reserved email domains, PTS fiction phone numbers,
organisationsnummer with an invalid check digit, names with å/ä/ö.
"""

import itertools
import random

from crm.fictional import email_for, fiction_phone, fictional_orgnr, person_name

_sequence = itertools.count(1)
# Deterministic per test process; never the global `random` module.
_rng = random.Random(1101)


def unique_suffix() -> str:
    """A short, process-unique suffix for names that must not collide between tests."""
    return f"{next(_sequence):04d}"


def fictional_email(local: str = "kontakt", *, domain: str = "exempel.test") -> str:
    """A unique reserved-domain email address (never a real one)."""
    return email_for(local, unique_suffix(), domain)


def fictional_person() -> dict[str, str]:
    """`{"first", "last", "name", "email", "phone"}` for a made-up person."""
    first, last = person_name(_rng)
    return {
        "first": first,
        "last": last,
        "name": f"{first} {last}",
        "email": email_for(first, f"{last}.{unique_suffix()}", "exempel.test"),
        "phone": fiction_phone(_rng),
    }


def fictional_orgnr_value() -> str:
    """An organisationsnummer that fails the Luhn check (can never be a real company)."""
    return fictional_orgnr(_rng)
