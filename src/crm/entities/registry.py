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
from collections.abc import Awaitable, Callable, Iterator, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Literal, get_args

from psycopg import sql

FieldType = Literal[
    "text",
    "select",
    "user",
    "date",
    "money",
    # Integer minor units (öre), e.g. deals.amount_minor (#37).
    "money_minor",
    "boolean",
    "longtext",
    "relation",
    "json",
    # Tags through a junction table (#38); computed, filtered with "is any of".
    "tags",
]
FIELD_TYPES: frozenset[str] = frozenset(get_args(FieldType))

_IDENTIFIER = re.compile(r"^[a-z][a-z0-9_]*$")


class RegistryError(ValueError):
    """An invalid entity type or field definition."""


Editor = Literal[
    "text",
    "longtext",
    "select",
    "multiselect",
    "user",
    "date",
    "money",
    "number",
    "boolean",
    "email",
    "phone",
    "url",
    "relation",
    "orgnr",
]
EDITORS: frozenset[str] = frozenset(get_args(Editor))


@dataclass(frozen=True)
class OrgOptions:
    """A select field whose options are per-org rows in `field_options` (#35)."""

    object_type: str
    field_key: str


class DeferredSQL(sql.Composable):
    """A computed field's SQL that only the request can know (#139: the contacts an open
    newsletter suppression hits, found by hashing addresses with the organization's key).

        FieldSpec(..., computed=True, sql_expr=DeferredSQL(resolve))

    `resolve(conn, ctx)` returns the real composable; `crm.records.query.prepare_fields`
    swaps it in before a list filters or sorts on the field. Running the placeholder
    itself is a programming error, never a silently wrong result."""

    def __init__(self, resolve: Callable[[Any, Any], Awaitable[sql.Composable]]) -> None:
        super().__init__(resolve)
        self.resolve = resolve

    def as_bytes(self, context: Any = None) -> bytes:
        raise RuntimeError("DeferredSQL was not prepared (crm.records.query.prepare_fields)")


@dataclass(frozen=True)
class FieldSpec:
    """How a field is labelled and rendered in the timeline, Papperskorg, lists (#38),
    editors and record pages (#39) and the import mapping.

    The list metadata (#35) is optional; fields without it are history-only.
    """

    label_key: str
    type: str
    # Allowed values of a fixed `select` field (shown through `<label_key>.<value>`).
    options: tuple[str, ...] | None = None
    # Or: the org's own options from `field_options` (labels are org data).
    org_options: OrgOptions | None = None
    sortable: bool = False
    filterable: bool = False
    editable: bool = False
    editor: str | None = None
    # The column's SQL in lists, filters and sorting; a psycopg `sql` composable, never a
    # string. None means the column itself.
    sql_expr: sql.Composable | None = None
    default_visible: bool = False
    # Default column width in px.
    width: int | None = None
    # Group on the record page and in the column chooser, a catalogue key.
    group: str | None = None
    # Read-only field another epic computes (e.g. Nästa uppföljning); not a column.
    computed: bool = False
    # A `relation` field's target entity type: the timeline shows its record's name (#36).
    relation_to: str | None = None
    # An organization's custom field (#47, crm.kunder.custom_fields): its own label (org
    # data, not a catalogue key), help text, key in `custom_fields` and visibility rule.
    label: str | None = None
    help_text: str | None = None
    custom_key: str | None = None
    visible_when: Mapping[str, Any] | None = None
    # A field template's hint for the UI (#48: the Attestro tier suggestion).
    hint: Mapping[str, Any] | None = None
    # A deadline (#93 Nästa uppföljning): the date filters also offer "Försenad".
    due: bool = False
    # Trusted SQL over the list row `t` that the `empty` filter ("Saknas") also requires
    # (#93: on Affärer only open deals lack a next follow-up).
    empty_condition: sql.Composable | None = None

    # Every row has a value (a computed status that ends in an "else"): "är tom" and
    # "är inte tom" would match nothing or everything, so they are not offered.
    always_set: bool = False

    def __post_init__(self) -> None:
        if self.type not in FIELD_TYPES:
            raise RegistryError(f"unknown field type {self.type!r}")
        if self.type == "select" and not (self.options or self.org_options):
            raise RegistryError("a select field needs options or org_options")
        if self.options and self.org_options:
            raise RegistryError("a select field has fixed options or org_options, not both")
        if self.type != "select" and (self.options is not None or self.org_options):
            raise RegistryError("only select fields have options")
        if self.editor is not None and self.editor not in EDITORS:
            raise RegistryError(f"unknown editor {self.editor!r}")
        if self.sql_expr is not None and not isinstance(self.sql_expr, sql.Composable):
            raise RegistryError("sql_expr must be a psycopg sql composable")
        if self.computed and (self.editable or self.sql_expr is None):
            raise RegistryError("a computed field is read-only and needs sql_expr")
        if self.relation_to is not None and self.type != "relation":
            raise RegistryError("only relation fields have relation_to")


@dataclass(frozen=True)
class Ownable:
    """The owner column of an ownable entity (#30), added with crm_add_owner_column.

    `label_key` is "Ansvarig" by default; the follow-up epic may use "Tilldelad".
    """

    column: str = "owner_user_id"
    label_key: str = "fields.common.owner.label"
    # Trusted SQL over the table: only rows meeting it are handed over (#31), e.g. open
    # tasks (#41: "status <> 'done'"). None: every row.
    handover_condition: str | None = None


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
    # May be deleted and restored through the generic `/records/{type}/delete|restore`
    # (record pages, the undo toast, the Papperskorg) with `records.delete` and
    # `records.restore_own|any`. Only for types whose own routes need no more than that.
    # Configuration (tags, options, packages …) and rows with bookkeeping (follow-ups,
    # contributions) stay False: their own routes hold the rules; admins (with
    # `org.settings.update`) may still restore them from the Papperskorg (security review
    # 2026-12-06, finding 6).
    generic_trash: bool = False
    # Rows only one user may see (#43: private saved views, favorites): `(condition, owner
    # column)`, both trusted SQL over the table. A row meeting the condition is visible only
    # to the user in the owner column; the timeline answers 404 to everyone else.
    private_rows: tuple[str, str] | None = None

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

    def add_field(self, entity_type: str, name: str, spec: FieldSpec) -> None:
        """Add a computed, read-only field to a registered entity (another epic's column in
        its lists, e.g. FUP's next follow-up), without editing the entity's module."""
        entity = self.get(entity_type)
        if not spec.computed:
            raise RegistryError("only computed fields can be added to a registered entity")
        if not _IDENTIFIER.fullmatch(name) or name in entity.fields:
            raise RegistryError(f"invalid or duplicate field name {name!r}")
        object.__setattr__(entity, "fields", MappingProxyType({**entity.fields, name: spec}))

    def add_history_field(self, entity_type: str, name: str, spec: FieldSpec) -> None:
        """Add a history-only field (no list metadata) to a registered entity, e.g. the
        `custom_fields` column of #47, whose history rows are `custom_fields.<key>`."""
        entity = self.get(entity_type)
        if spec.sortable or spec.filterable or spec.editable or spec.computed:
            raise RegistryError("a history-only field has no list metadata")
        if not _IDENTIFIER.fullmatch(name) or name in entity.fields:
            raise RegistryError(f"invalid or duplicate field name {name!r}")
        object.__setattr__(entity, "fields", MappingProxyType({**entity.fields, name: spec}))

    def remove_field(self, entity_type: str, name: str) -> None:
        """For tests."""
        entity = self.get(entity_type)
        fields = dict(entity.fields)
        fields.pop(name, None)
        object.__setattr__(entity, "fields", MappingProxyType(fields))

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
            "access_until": FieldSpec("fields.membership.access_until", "date"),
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

# API keys of the public REST API (#135). The key and its hash are never in history.
REGISTRY.register(
    EntityType(
        entity_type="api_key",
        table="api_keys",
        label_key="entities.api_key",
        display_sql="name",
        href_template="/o/{org_slug}/settings/api",
        fields={
            "name": FieldSpec("fields.api_key.name", "text"),
            "key_prefix": FieldSpec("fields.api_key.key_prefix", "text"),
            "scopes": FieldSpec("fields.api_key.scopes", "json"),
            "expires_at": FieldSpec("fields.api_key.expires_at", "date"),
            "revoked_at": FieldSpec("fields.api_key.revoked_at", "date"),
            "revoked_by_user_id": FieldSpec("fields.api_key.revoked_by", "user"),
        },
        unique_constraints={"api_keys_key_prefix_key": ("key_prefix",)},
    )
)

REGISTRY.register(
    EntityType(
        entity_type="field_option",
        table="field_options",
        label_key="entities.field_option",
        display_sql="label",
        href_template="/o/{org_slug}/settings",
        fields={
            "object_type": FieldSpec(
                "fields.field_option.object_type", "select", ("company", "person", "deal")
            ),
            "field_key": FieldSpec("fields.field_option.field_key", "text"),
            "value": FieldSpec("fields.field_option.value", "text"),
            "label": FieldSpec("fields.field_option.label", "text"),
            "color": FieldSpec("fields.field_option.color", "text"),
            "is_default": FieldSpec("fields.field_option.is_default", "boolean"),
            "is_system": FieldSpec("fields.field_option.is_system", "boolean"),
            "is_active": FieldSpec("fields.field_option.is_active", "boolean"),
        },
        unique_constraints={
            "field_options_organization_value_key": ("object_type", "field_key", "value")
        },
        soft_deletable=True,
    )
)

REGISTRY.register(
    EntityType(
        entity_type="tag",
        table="tags",
        label_key="entities.tag",
        display_sql="name",
        href_template="/o/{org_slug}/settings",
        fields={
            "name": FieldSpec("fields.tag.name", "text"),
            "color": FieldSpec("fields.tag.color", "text"),
        },
        unique_constraints={"tags_organization_name_key": ("name",)},
        soft_deletable=True,
    )
)
