"""crm.legal.versions matches the front matter of the documents in docs/legal/ (#114).

Bumping a document's version (or the sub-processor list's change date) without bumping
the constant, or the other way round, fails here: the server would check an acceptance
against another version than the one the page shows.
"""

from datetime import date
from pathlib import Path

from crm.legal import versions

LEGAL = Path(__file__).resolve().parents[2] / "docs" / "legal"


def front_matter(name: str) -> dict[str, str]:
    lines = (LEGAL / name).read_text(encoding="utf-8").splitlines()
    assert lines[0] == "---", f"{name} must start with a front-matter block"
    end = lines.index("---", 1)
    values = {}
    for line in lines[1:end]:
        key, _, value = line.partition(":")
        values[key.strip()] = value.strip()
    return values


def test_dpa_version_matches_the_document() -> None:
    assert front_matter("personuppgiftsbitradesavtal.md")["version"] == versions.DPA_VERSION


def test_subprocessor_version_and_change_date_match_the_list() -> None:
    meta = front_matter("underbitraden.md")
    assert meta["version"] == versions.SUBPROCESSORS_VERSION
    assert date.fromisoformat(meta["changed_at"]) == versions.SUBPROCESSORS_CHANGED_AT
