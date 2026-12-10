"""Offboarding (#118): the deletion order, the journal's org entries, the certificate."""

import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest

from crm.gdpr import journal
from crm.tenant.offboarding import OffboardingError, certificate_html, name_hash, purge_order


def test_referencing_tables_go_before_the_tables_they_reference() -> None:
    edges: list[tuple[str, str | None]] = [
        ("audit_log", None),
        ("record_events", None),
        ("companies", None),
        ("people", None),
        ("deals", None),
        ("memberships", None),
        ("people", "companies"),
        ("deals", "people"),
        ("deals", "companies"),
        ("companies", "memberships"),
        ("people", "memberships"),
    ]

    order = purge_order(edges)

    assert order.index("deals") < order.index("people") < order.index("companies")
    assert order.index("companies") < order.index("memberships")
    assert order[-2:] == ["record_events", "audit_log"]
    assert sorted(order) == sorted({t for t, _ in edges})


def test_a_cycle_is_refused() -> None:
    with pytest.raises(OffboardingError, match="cycle"):
        purge_order([("a", "b"), ("b", "a")])


def test_the_journal_keeps_org_purges_apart_from_erasures(tmp_path: Path) -> None:
    org = uuid.uuid4()
    at = datetime(2027, 1, 8, 2, 50, tzinfo=UTC)
    journal.append(tmp_path, journal.OrgPurgeEntry(org, at))
    journal.append(
        tmp_path, journal.entry_for(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), ["a" * 64], at)
    )
    line = (tmp_path / "2027-01.jsonl").read_text().splitlines()[0]

    assert (
        line == f'{{"kind":"org_purge","org_id":"{org}","purged_at":"2027-01-08T02:50:00+00:00"}}'
    )
    assert [e.org_id for e in journal.read_org_purges(tmp_path)] == [org]
    assert len(list(journal.read(tmp_path))) == 1
    assert journal.damaged_lines(tmp_path) == 0
    assert list(journal.read_org_purges(tmp_path, since=datetime(2027, 2, 1, tzinfo=UTC))) == []


def test_the_certificate_is_swedish_and_holds_no_name() -> None:
    org = uuid.uuid4()
    at = datetime(2027, 1, 8, 1, 50, tzinfo=UTC)
    page = certificate_html(
        {
            "purged_org_id": org,
            "org_name_sha256": name_hash("Exempel AB"),
            "started_at": datetime(2026, 12, 9, 9, 0, tzinfo=UTC),
            "scheduled_at": datetime(2027, 1, 8, 9, 0, tzinfo=UTC),
            "purged_at": at,
            "export_at": None,
            "counts": {"companies": 12, "<script>": 1},
        }
    )

    assert "<title>Intyg om radering</title>" in page
    assert str(org) in page and name_hash("Exempel AB") in page
    assert "Exempel AB" not in page
    assert "2027-01-08 02:50" in page  # Swedish time
    assert "<td>companies</td><td>12</td>" in page
    assert "&lt;script&gt;" in page and "<script>" not in page
    assert "Ingen (undantag)" in page
    assert "{{" not in page
