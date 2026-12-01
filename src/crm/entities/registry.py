"""The entity registry: what each tracked entity type is called, where it lives and how
its fields are shown.

`record_events.entity_type` values are the keys here. Every epic that attaches history
to a new table (`select crm_track_history('<table>', '<entity_type>')`) registers the
entity type in the same change:

    REGISTRY.register(EntityType(
        entity_type="company",
        table="companies",
        label_key="entities.company",          # .singular "företag", .definite "företaget"
        display_sql="name",
        href_template="/o/{org_slug}/companies/{id}",
        fields={"name": FieldSpec("fields.company.name", "text")},
        ownable=Ownable("owner_user_id"),
    ))
"""

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Literal, get_args

FieldType = Literal[
    "text", "select", "user", "date", "money", "boolean", "longtext", "relation", "json"
]
FIELD_TYPES: frozenset[str] = frozenset(get_args(FieldType))

_IDENTIFIER = re.compile(r"^[a-z][a-z0-9_]*$")


class RegistryError(ValueError):
    """An invalid entity type or field definition."""


@dataclass(frozen=True)
class FieldSpec:
    """How a field is labelled and rendered in the timeline and Papperskorg."""

    label_key: str
    type: str
    # Allowed values of a `select` field (shown through `<label_key>.<value>`).
    options: tuple[str, ...] | None = None

    def __post_init__(self) -> None:
        if self.type not in FIELD_TYPES:
            raise RegistryError(f"unknown field type {self.type!r}")
        if self.type == "select" and not self.options:
            raise RegistryError("a select field needs options")
        if self.type != "select" and self.options is not None:
            raise RegistryError("only select fields have options")


@dataclass(frozen=True)
class Ownable:
    """The owner column of an ownable entity (#30), added with crm_add_owner_column.

    `label_key` is "Ansvarig" by default; the follow-up epic may use "Tilldelad".
    """

    column: str = "owner_user_id"
    label_key: str = "fields.common.owner.label"


@dataclass(frozen=True)
class ParentRef:
    """A reference to a parent record, e.g. a contact's company."""

    column: str
    entity_type: str


@dataclass(frozen=True)
class EntityType:
    entity_type: str
    table: str
    # Catalog key prefix with `.singular` and `.definite` forms ("företag"/"företaget").
    label_key: str
    # SQL expression over the table's columns that names one record in lists.
    display_sql: str
    # Link to the record page; placeholders {org_slug} and {id}.
    href_template: str
    fields: Mapping[str, FieldSpec]
    # The owner column (Ansvarig, #30), if the entity has one.
    ownable: "Ownable | None" = None
    parent_refs: tuple[ParentRef, ...] = ()
    # Business-unique keys by constraint or unique-index name: duplicate checks, merges
    # and restore conflicts (#21).
    unique_constraints: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    # Has deleted_at/deleted_by_user_id: soft delete, restore and the Papperskorg (#21).
    soft_deletable: bool = False

    def __post_init__(self) -> None:
        for name in (self.entity_type, self.table):
            if not _IDENTIFIER.fullmatch(name):
                raise RegistryError(f"invalid identifier {name!r}")
        if not self.href_template.startswith("/"):
            raise RegistryError("href_template must be an app path")
        for column, spec in self.fields.items():
            if not _IDENTIFIER.fullmatch(column):
                raise RegistryError(f"invalid field name {column!r}")
            if not isinstance(spec, FieldSpec):
                raise RegistryError(f"field {column!r} needs a FieldSpec")
        # Frozen dataclass with a read-only view of the fields.
        object.__setattr__(self, "fields", MappingProxyType(dict(self.fields)))
        object.__setattr__(
            self, "unique_constraints", MappingProxyType(dict(self.unique_constraints))
        )

    def field_spec(self, name: str) -> FieldSpec | None:
        """The spec of a `record_events.field` value; `settings.followUp` -> `settings`."""
        return self.fields.get(name.split(".", 1)[0])


class EntityRegistry:
    def __init__(self) -> None:
        self._types: dict[str, EntityType] = {}

    def register(self, entity: EntityType) -> EntityType:
        if entity.entity_type in self._types:
            raise RegistryError(f"entity type {entity.entity_type!r} is already registered")
        if any(e.table == entity.table for e in self._types.values()):
            raise RegistryError(f"table {entity.table!r} is already registered")
        self._types[entity.entity_type] = entity
        return entity

    def unregister(self, entity_type: str) -> None:
        """Remove an entity type (tests register fixture entities and remove them again)."""
        self._types.pop(entity_type, None)

    def get(self, entity_type: str) -> EntityType:
        try:
            return self._types[entity_type]
        except KeyError:
            raise RegistryError(f"unknown entity type {entity_type!r}") from None

    def by_table(self, table: str) -> EntityType | None:
        return next((e for e in self._types.values() if e.table == table), None)

    def __iter__(self) -> Iterator[EntityType]:
        return iter(self._types.values())

    def __contains__(self, entity_type: object) -> bool:
        return entity_type in self._types


ROLES = ("owner", "admin", "member", "read_only")

REGISTRY = EntityRegistry()

REGISTRY.register(
    EntityType(
        entity_type="organization",
        table="organizations",
        label_key="entities.organization",
        display_sql="name",
        href_template="/o/{org_slug}/settings",
        fields={
            "name": FieldSpec("fields.organization.name", "text"),
            "slug": FieldSpec("fields.organization.slug", "text"),
            "kind": FieldSpec(
                "fields.organization.kind", "select", ("company", "association", "other")
            ),
            "default_locale": FieldSpec(
                "fields.organization.default_locale", "select", ("sv", "en")
            ),
            "time_zone": FieldSpec("fields.organization.time_zone", "text"),
            "currency": FieldSpec("fields.organization.currency", "text"),
            "accent_color": FieldSpec(
                "fields.organization.accent_color",
                "select",
                ("slate", "blue", "green", "amber", "red", "violet", "teal", "pink"),
            ),
            # Diffed per top-level key: record_events.field = "settings.<key>".
            "settings": FieldSpec("fields.organization.settings", "json"),
            "archived_at": FieldSpec("fields.organization.archived_at", "date"),
        },
        unique_constraints={"organizations_slug_key": ("slug",)},
    )
)

REGISTRY.register(
    EntityType(
        entity_type="membership",
        table="memberships",
        label_key="entities.membership",
        display_sql="(select u.display_name from users u where u.id = memberships.user_id)",
        href_template="/o/{org_slug}/settings/members",
        fields={
            "user_id": FieldSpec("fields.membership.user", "user"),
            "role": FieldSpec("fields.membership.role", "select", ROLES),
            "status": FieldSpec("fields.membership.status", "select", ("active", "deactivated")),
            "title": FieldSpec("fields.membership.title", "text"),
            "joined_at": FieldSpec("fields.membership.joined_at", "date"),
            "invited_by_user_id": FieldSpec("fields.membership.invited_by", "user"),
            "deactivated_at": FieldSpec("fields.membership.deactivated_at", "date"),
            "deactivated_by_user_id": FieldSpec("fields.membership.deactivated_by", "user"),
            "previous_role": FieldSpec("fields.membership.previous_role", "select", ROLES),
        },
        parent_refs=(ParentRef("organization_id", "organization"),),
        unique_constraints={"memberships_organization_user_key": ("organization_id", "user_id")},
    )
)

REGISTRY.register(
    EntityType(
        entity_type="invitation",
        table="invitations",
        label_key="entities.invitation",
        display_sql="email",
        href_template="/o/{org_slug}/settings/members",
        fields={
            "email": FieldSpec("fields.invitation.email", "text"),
            "role": FieldSpec("fields.invitation.role", "select", ROLES),
            "message": FieldSpec("fields.invitation.message", "longtext"),
            "require_email_match": FieldSpec("fields.invitation.require_email_match", "boolean"),
            "expires_at": FieldSpec("fields.invitation.expires_at", "date"),
            "accepted_at": FieldSpec("fields.invitation.accepted_at", "date"),
            "accepted_by_user_id": FieldSpec("fields.invitation.accepted_by", "user"),
            "revoked_at": FieldSpec("fields.invitation.revoked_at", "date"),
            "revoked_by_user_id": FieldSpec("fields.invitation.revoked_by", "user"),
        },
        unique_constraints={"invitations_organization_id_email_pending_key": ("email",)},
    )
)
