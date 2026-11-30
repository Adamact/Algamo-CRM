import pytest

from crm.entities.registry import (
    REGISTRY,
    EntityRegistry,
    EntityType,
    FieldSpec,
    RegistryError,
)


def _entity(entity_type: str = "company", table: str = "companies") -> EntityType:
    return EntityType(
        entity_type=entity_type,
        table=table,
        label_key=f"entities.{entity_type}",
        display_sql="name",
        href_template="/o/{org_slug}/companies/{id}",
        fields={"name": FieldSpec("fields.company.name", "text")},
    )


def test_registers_and_finds_entity_types() -> None:
    registry = EntityRegistry()
    company = registry.register(_entity())

    assert registry.get("company") is company
    assert registry.by_table("companies") is company
    assert "company" in registry
    assert list(registry) == [company]


def test_rejects_a_duplicate_entity_type() -> None:
    registry = EntityRegistry()
    registry.register(_entity())

    with pytest.raises(RegistryError, match="already registered"):
        registry.register(_entity())
    with pytest.raises(RegistryError, match="table 'companies'"):
        registry.register(_entity("company_copy", "companies"))


def test_unknown_entity_type() -> None:
    with pytest.raises(RegistryError, match="unknown entity type"):
        EntityRegistry().get("nope")


@pytest.mark.parametrize("field_type", ["string", "enum", "", "Text"])
def test_rejects_unknown_field_types(field_type: str) -> None:
    with pytest.raises(RegistryError, match="unknown field type"):
        FieldSpec("fields.x", field_type)


def test_select_fields_need_options_and_only_they_have_them() -> None:
    with pytest.raises(RegistryError, match="needs options"):
        FieldSpec("fields.x", "select")
    with pytest.raises(RegistryError, match="only select"):
        FieldSpec("fields.x", "text", ("a",))


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"entity_type": "Company"}, "invalid identifier"),
        ({"table": "companies; drop"}, "invalid identifier"),
        ({"href_template": "https://evil.example"}, "app path"),
        ({"fields": {"Name": FieldSpec("f", "text")}}, "invalid field name"),
    ],
)
def test_rejects_invalid_definitions(kwargs: dict[str, object], message: str) -> None:
    base = {
        "entity_type": "company",
        "table": "companies",
        "label_key": "entities.company",
        "display_sql": "name",
        "href_template": "/o/{org_slug}/companies/{id}",
        "fields": {"name": FieldSpec("fields.company.name", "text")},
    }
    with pytest.raises(RegistryError, match=message):
        EntityType(**{**base, **kwargs})  # type: ignore[arg-type]


def test_fields_are_read_only() -> None:
    entity = _entity()

    with pytest.raises(TypeError):
        entity.fields["extra"] = FieldSpec("f", "text")  # type: ignore[index]


def test_organization_and_membership_are_registered() -> None:
    organization = REGISTRY.get("organization")
    membership = REGISTRY.get("membership")

    assert organization.table == "organizations"
    assert membership.table == "memberships"
    assert organization.field_spec("settings.followUp") == organization.fields["settings"]
    assert membership.fields["role"].options == ("owner", "admin", "member", "read_only")
