"""The saved view config (#43), version 1.

    {"version": 1, "search": "", "filters": [Filter], "sorts": [{"field", "desc"}],
     "columns": [{"key", "width", "visible"}], "layout"?, "pipeline_id"?, "show_closed"?}

`layout`, `pipeline_id` and `show_closed` are the deals board's (#45): a view can open
as the kanban of one pipeline with the closed columns expanded.

`filters` use the #38 filter schema (crm.records.filters) and are checked against the
registry exactly like a list request, so a saved view can always be listed. An empty
`columns` list means the table's default columns. The frontend twin is
frontend/src/features/views/viewConfig.ts; the URL state uses the same shape, so
`Uppdatera vy` is a straight copy. A future version 2 migrates configs by `version`.
"""

from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from crm.core.errors import ApiError
from crm.entities.registry import REGISTRY, EntityType
from crm.records.filters import Filter, build_filter
from crm.records.query import MAX_SORTS, parse_sort
from crm.tenant.context import OrgContext


class SortSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: str = Field(max_length=63)
    desc: bool = False


class ColumnSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(max_length=63)
    width: int | None = Field(default=None, ge=40, le=1200)
    visible: bool = True


class ViewConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Literal[1] = 1
    search: str = Field(default="", max_length=200)
    filters: list[Filter] = Field(default_factory=list, max_length=20)
    sorts: list[SortSpec] = Field(default_factory=list, max_length=MAX_SORTS)
    columns: list[ColumnSpec] = Field(default_factory=list, max_length=80)
    layout: Literal["table", "kanban"] | None = None
    pipeline_id: UUID | None = None
    show_closed: bool | None = None


def invalid_config(reason: str, field: str | None = None) -> ApiError:
    return ApiError(400, "invalid_view_config", details={"reason": reason, "field": field})


def validate_config(
    ctx: OrgContext, object_type: str, raw: Any, entity: EntityType | None = None
) -> dict[str, Any]:
    """The normalized config as JSON, or 400 `invalid_view_config` / `invalid_filter`.
    `entity` is the organization's (with its custom fields, #47); default the registry's."""
    try:
        config = ViewConfig.model_validate(raw)
    except ValidationError:
        raise invalid_config("schema") from None
    entity = entity or REGISTRY.get(object_type)
    for item in config.filters:
        build_filter(ctx, entity, item)
    if config.sorts:
        try:
            parse_sort(
                entity, ",".join(f"{s.field}:{'desc' if s.desc else 'asc'}" for s in config.sorts)
            )
        except ApiError:
            raise invalid_config("sort") from None
    keys = [column.key for column in config.columns]
    if len(set(keys)) != len(keys):
        raise invalid_config("columns")
    for key in keys:
        if key not in entity.fields:
            raise invalid_config("column", key)
    return config.model_dump(mode="json", exclude_none=True)


def default_config(**overrides: Any) -> dict[str, Any]:
    return ViewConfig.model_validate(overrides).model_dump(mode="json", exclude_none=True)
