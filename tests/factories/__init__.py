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

Only fictional data (R2): email domains `*.example` / `*.test`, names that are clearly
made up. The fictional-data library and seeders arrive in #11.
"""

import itertools

_sequence = itertools.count(1)


def unique_suffix() -> str:
    """A short, process-unique suffix for names that must not collide between tests."""
    return f"{next(_sequence):04d}"


def fictional_email(local: str = "kontakt", *, domain: str = "exempel.test") -> str:
    """A reserved-domain email address (never a real one)."""
    return f"{local}.{unique_suffix()}@{domain}"
