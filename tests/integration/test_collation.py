import pytest

from .conftest import AppConnection

pytestmark = pytest.mark.integration


async def test_swedish_collation_sorts_aao_after_z(app_conn: AppConnection) -> None:
    cur = await app_conn.execute(
        """
        select name
        from unnest(%s::text[]) as name
        order by name collate "sv-SE-x-icu"
        """,
        (["Öberg", "Andersson", "Ärlig", "Zander", "Åkesson"],),
    )

    assert [row["name"] for row in await cur.fetchall()] == [
        "Andersson",
        "Zander",
        "Åkesson",
        "Ärlig",
        "Öberg",
    ]


async def test_baseline_extensions_are_installed(app_conn: AppConnection) -> None:
    cur = await app_conn.execute(
        "select extname from pg_extension where extname in ('pg_trgm', 'unaccent') order by 1"
    )

    assert [row["extname"] for row in await cur.fetchall()] == ["pg_trgm", "unaccent"]
