"""Import staging without a database (#54): mapping, normalization, the personnummer guard."""

import string

from crm.domain.org_number import luhn_valid
from crm.imports import staging


def personnummer(template: str = "811218-987?") -> str:
    """A Luhn-valid personnummer built at run time (R2: none is stored in the repo)."""
    for digit in string.digits:
        candidate = template.replace("?", digit)
        if luhn_valid(candidate.replace("-", "")):
            return candidate
    raise AssertionError(template)


MAPPING = {
    "version": 1,
    "columns": {
        "c1": {"entity": "contact", "field": "full_name"},
        "c2": {"entity": "contact", "field": "phone"},
        "c3": {"entity": "contact", "field": "email"},
        "c4": {"entity": "company", "field": "name"},
        "c5": {"entity": "deal", "field": "name"},  # not part of this shape: dropped
        "c6": "garbage",
    },
}


def test_mapping_keeps_only_the_shapes_entities() -> None:
    mapped = staging.mapped_columns(MAPPING, "contacts_with_company")

    assert mapped == {
        "c1": ("contact", "full_name"),
        "c2": ("contact", "phone"),
        "c3": ("contact", "email"),
        "c4": ("company", "name"),
    }
    assert staging.mapped_columns({}, "companies") == {}


def test_a_source_row_becomes_one_staged_row_per_entity_with_normalized_values() -> None:
    mapped = staging.mapped_columns(MAPPING, "contacts_with_company")

    rows = staging.stage_row(
        "contacts_with_company",
        mapped,
        {"c1": "Anna Berg", "c2": "070-174 06 05", "c4": "Ängsbacka AB", "unmapped": "x"},
    )

    assert [(r.entity_type, r.status) for r in rows] == [("contact", "valid"), ("company", "valid")]
    assert rows[0].values == {"first_name": "Anna", "last_name": "Berg", "phone": "+46701740605"}
    assert rows[1].values == {"name": "Ängsbacka AB"}


def test_the_optional_company_part_is_skipped_when_the_row_has_none() -> None:
    mapped = staging.mapped_columns(MAPPING, "contacts_with_company")

    rows = staging.stage_row("contacts_with_company", mapped, {"c1": "Anna Berg", "c4": "  "})

    assert [r.entity_type for r in rows] == ["contact"]


def test_invalid_values_become_issues_that_keep_the_input() -> None:
    mapped = staging.mapped_columns(MAPPING, "contacts")

    [row] = staging.stage_row("contacts", mapped, {"c1": "Anna Berg", "c3": "fel@"})

    assert row.status == "error"
    assert row.values == {"first_name": "Anna", "last_name": "Berg"}
    assert row.issues == [
        {
            "field": "email",
            "code": "invalid_email",
            "severity": "error",
            "params": {},
            "input": "fel@",
        }
    ]


def test_a_row_without_required_values_is_an_error() -> None:
    [row] = staging.stage_row("companies", {"c1": ("company", "city")}, {"c1": "Umeå"})

    assert row.status == "error"
    assert row.issues[0]["code"] == "required_missing"
    assert "input" not in row.issues[0]


def test_personal_id_guard_flags_a_column_at_twenty_percent() -> None:
    mapped = {"c1": ("contact", "full_name"), "c2": ("contact", "description")}
    pnr = personnummer()
    rows = [{"c1": f"Person {i}", "c2": pnr if i < 2 else "Kund"} for i in range(10)]

    assert staging.personal_id_column(rows, mapped, []) == "c2"
    assert staging.personal_id_column(rows, mapped, ["c2"]) is None
    assert staging.personal_id_column(rows[1:], mapped, []) is None  # 1 of 9: below 20 %


def test_clearing_invalid_optional_values_keeps_required_errors() -> None:
    values, issues = staging.validate("contact", {"first_name": "Anna", "email": "fel@"})
    cleared = staging.without_field_errors("contact", values, issues)

    assert cleared == ({"first_name": "Anna"}, [])
    values, issues = staging.validate("company", {"city": "Umeå"})
    assert staging.without_field_errors("company", values, issues) is None


def test_deal_amounts_validate_again_from_stored_values() -> None:
    values, _ = staging.validate("deal", {"name": "Avtal", "amount": "12 500 kr"})

    again, issues = staging.validate("deal", staging.as_raw("deal", values))

    assert again == values == {"name": "Avtal", "amount_minor": 1_250_000, "currency": "SEK"}
    assert issues == []
