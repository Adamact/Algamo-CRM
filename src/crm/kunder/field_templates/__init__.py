"""Field templates (#47): an organization-specific set of custom fields, applied as data.

    register_field_template("attestro", FieldTemplate("company", (
        TemplateField("tier", "Nivå", "select", options=("Bas", "Plus")),
    )))

`apply_field_template(conn, ctx, name)` creates the template's fields that the
organization does not have yet (matched by key) and adds missing select options, so
running it twice changes nothing. Fields it creates carry `source_template = <name>`. The
Attestro profile (#48) and, later, a partner organization's sponsor profile are one
module each; templates never name a real organization (R2).
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from crm.audit.service import log_audit_as
from crm.kunder import custom_fields
from crm.kunder.custom_fields import DefinitionInput, VisibleWhen
from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection


@dataclass(frozen=True)
class TemplateField:
    key: str
    label: str
    type: str
    help_text: str | None = None
    is_required: bool = False
    # Labels, or (value, label) pairs when the values matter (e.g. `fortnox`).
    options: Sequence[str | tuple[str, str]] = ()
    # {"field_key": "<another key or registry field>", "equals": <value>}
    visible_when: dict[str, Any] | None = None


@dataclass(frozen=True)
class FieldTemplate:
    object_type: str
    fields: Sequence[TemplateField] = field(default_factory=tuple)
    # {field key: hint sent with the field in GET /meta/{entity}} (#48).
    hints: dict[str, dict[str, Any]] = field(default_factory=dict)


_templates: dict[str, FieldTemplate] = {}


class UnknownFieldTemplate(ValueError):
    pass


def register_field_template(name: str, template: FieldTemplate) -> None:
    _templates[name] = template


def unregister_field_template(name: str) -> None:
    """For tests."""
    _templates.pop(name, None)


def field_hint(name: str, key: str) -> dict[str, Any] | None:
    """The hint a template gives one of its fields; None for unknown templates."""
    template = _templates.get(name)
    return template.hints.get(key) if template else None


def _pairs(options: Sequence[str | tuple[str, str]]) -> list[tuple[str, str]] | None:
    pairs = [o for o in options if isinstance(o, tuple)]
    return pairs or None


def _labels(options: Sequence[str | tuple[str, str]]) -> list[str] | None:
    labels = [o for o in options if isinstance(o, str)]
    return labels or None


def field_template(name: str) -> FieldTemplate:
    try:
        return _templates[name]
    except KeyError:
        raise UnknownFieldTemplate(name) from None


async def apply_field_template(conn: Connection, ctx: OrgContext, name: str) -> dict[str, int]:
    """Create the missing fields and options; returns `{"created": n, "existing": m}`."""
    template = field_template(name)
    existing = {
        d["key"]: d for d in await custom_fields.definitions(conn, ctx.org.id, template.object_type)
    }
    created = 0
    for item in template.fields:
        if item.key in existing:
            if item.options and existing[item.key]["type"] in ("select", "multi_select"):
                await custom_fields.update_definition(
                    conn,
                    ctx,
                    existing[item.key]["id"],
                    DefinitionInput(options=_labels(item.options)),
                    audit=False,
                    option_pairs=_pairs(item.options),
                )
            continue
        body = DefinitionInput(
            object_type=template.object_type,  # type: ignore[arg-type]
            label=item.label,
            help_text=item.help_text,
            type=item.type,  # type: ignore[arg-type]
            is_required=item.is_required,
            visible_when=VisibleWhen(**item.visible_when) if item.visible_when else None,
            options=_labels(item.options),
        )
        await custom_fields.create_definition(
            conn,
            ctx,
            body,
            source_template=name,
            key=item.key,
            audit=False,
            option_pairs=_pairs(item.options),
        )
        created += 1
    await log_audit_as(
        conn,
        organization_id=ctx.org.id,
        actor_user_id=ctx.user.id,
        actor_type="user" if ctx.user.id else "system",
        request_id=ctx.request_id,
        action="org.settings_updated",
        target=("organization", ctx.org.id),
        metadata={"section": "custom_fields", "template": name, "created": created},
    )
    return {"created": created, "existing": len(template.fields) - created}


@dataclass(frozen=True)
class _Org:
    id: Any
    time_zone: str = "Europe/Stockholm"


@dataclass(frozen=True)
class _User:
    id: Any = None


@dataclass(frozen=True)
class SystemContext:
    """The context `crm apply-field-template` runs as: the system actor, no user."""

    org: _Org
    user: _User = field(default_factory=_User)
    request_id: str | None = None

    @classmethod
    def for_org(cls, org_id: Any) -> "SystemContext":
        return cls(org=_Org(org_id))


# The shipped templates register themselves (Älgamo's Attestro profile, #48).
from crm.kunder.field_templates import attestro  # noqa: E402, F401
