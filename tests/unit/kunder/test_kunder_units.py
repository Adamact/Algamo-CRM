"""Registry field metadata and the per-field conflict comparison (#35)."""

from datetime import date
from decimal import Decimal
from uuid import UUID

import pytest
from psycopg import sql

from crm.entities.registry import REGISTRY, FieldSpec, OrgOptions, RegistryError
from crm.kunder.conflicts import _same, comparable


def test_select_fields_take_fixed_or_org_options() -> None:
    FieldSpec("f.stage", "select", org_options=OrgOptions("deal", "stage"))
    with pytest.raises(RegistryError):
        FieldSpec("f.stage", "select")
    with pytest.raises(RegistryError):
        FieldSpec("f.stage", "select", ("a",), org_options=OrgOptions("deal", "stage"))
    with pytest.raises(RegistryError):
        FieldSpec("f.name", "text", org_options=OrgOptions("deal", "stage"))


def test_list_metadata_is_validated() -> None:
    with pytest.raises(RegistryError):
        FieldSpec("f.name", "text", editor="wysiwyg")
    with pytest.raises(RegistryError):
        FieldSpec("f.name", "text", sql_expr="lower(name)")  # type: ignore[arg-type]
    with pytest.raises(RegistryError):
        FieldSpec("f.next", "date", computed=True)  # computed needs sql_expr


def test_other_epics_add_computed_fields_only() -> None:
    spec = FieldSpec("fields.tag.name", "date", computed=True, sql_expr=sql.SQL("now()"))
    REGISTRY.add_field("tag", "next_follow_up", spec)
    try:
        assert REGISTRY.get("tag").fields["next_follow_up"] is spec
        with pytest.raises(RegistryError):
            REGISTRY.add_field("tag", "next_follow_up", spec)
        with pytest.raises(RegistryError):
            REGISTRY.add_field("tag", "plain", FieldSpec("fields.tag.name", "text"))
    finally:
        REGISTRY.remove_field("tag", "next_follow_up")
    assert "next_follow_up" not in REGISTRY.get("tag").fields


@pytest.mark.parametrize(
    ("current", "expected", "same"),
    [
        ("Malmö", "Malmö", True),
        ("Malmö", "Malmo", False),
        (None, None, True),
        (None, "", False),
        (Decimal("100.00"), "100", True),
        (Decimal("100.00"), 100, True),
        (Decimal("100.50"), "100.5", True),
        (Decimal("100"), "100,5", False),
        (date(2026, 12, 1), "2026-12-01", True),
        (date(2026, 12, 1), "1 december", False),
        (UUID(int=1), str(UUID(int=1)), True),
        (True, True, True),
        (["a", "b"], ["a", "b"], True),
    ],
)
def test_same_compares_stored_and_submitted_values(current, expected, same) -> None:  # type: ignore[no-untyped-def]
    assert _same(current, expected) is same


def test_comparable_values_are_json_safe() -> None:
    assert comparable(Decimal("1.50")) == "1.5"
    assert comparable(date(2026, 1, 2)) == "2026-01-02"
    assert comparable({"a": UUID(int=0)}) == {"a": "00000000-0000-0000-0000-000000000000"}
