"""The deal (Affär), pipeline and stage entities (#37) in the registry. Stage and pipeline
are relation fields on a deal, so its history shows their current names, also after a
stage is renamed or removed."""

from psycopg import sql

from crm.entities.registry import REGISTRY, EntityType, FieldSpec, Ownable, ParentRef

ENTITY = "deal"
TABLE = "deals"

_F = "fields.deal"
_BASICS = "deals.groups.basics"
_VALUE = "deals.groups.value"
_OTHER = "deals.groups.other"

# "Saknas" on Nästa uppföljning (#93): a won or lost deal needs no next step.
OPEN_DEAL_SQL = sql.SQL(
    "exists (select 1 from pipeline_stages s where s.organization_id = t.organization_id"
    " and s.id = t.stage_id and s.category = 'open')"
)


def _field(
    name: str, type_: str = "text", options: tuple[str, ...] | None = None, **extra: object
) -> FieldSpec:
    return FieldSpec(f"{_F}.{name}", type_, options, **extra)  # type: ignore[arg-type]


PIPELINE = REGISTRY.register(
    EntityType(
        entity_type="pipeline",
        table="pipelines",
        label_key="entities.pipeline",
        display_sql="name",
        href_template="/o/{org_slug}/deals",
        fields={
            "name": FieldSpec("fields.pipeline.name", "text"),
            "kind": FieldSpec("fields.pipeline.kind", "select", ("sales", "sponsorship")),
            "is_default": FieldSpec("fields.pipeline.is_default", "boolean"),
            "currency": FieldSpec("fields.pipeline.currency", "text"),
        },
    )
)

PIPELINE_STAGE = REGISTRY.register(
    EntityType(
        entity_type="pipeline_stage",
        table="pipeline_stages",
        label_key="entities.pipeline_stage",
        display_sql="name",
        href_template="/o/{org_slug}/deals",
        fields={
            "key": FieldSpec("fields.pipeline_stage.key", "text"),
            "name": FieldSpec("fields.pipeline_stage.name", "text"),
            "category": FieldSpec(
                "fields.pipeline_stage.category", "select", ("open", "won", "lost")
            ),
            "probability": FieldSpec("fields.pipeline_stage.probability", "text"),
            "color": FieldSpec("fields.pipeline_stage.color", "text"),
            # Steg i tratten (#98).
            "funnel_step": FieldSpec(
                "fields.pipeline_stage.funnel_step", "select", ("meeting", "offer", "won")
            ),
        },
        parent_refs=(ParentRef("pipeline_id", "pipeline"),),
    )
)

DEAL = REGISTRY.register(
    EntityType(
        entity_type=ENTITY,
        table=TABLE,
        label_key="entities.deal",
        display_sql="name",
        href_template="/o/{org_slug}/deals/{id}",
        fields={
            "name": _field(
                "name",
                sortable=True,
                filterable=True,
                editable=True,
                editor="text",
                default_visible=True,
                width=240,
                group=_BASICS,
            ),
            "pipeline_id": _field(
                "pipeline",
                "relation",
                relation_to="pipeline",
                filterable=True,
                editable=True,
                editor="relation",
                group=_BASICS,
            ),
            "stage_id": _field(
                "stage",
                "relation",
                relation_to="pipeline_stage",
                sortable=True,
                filterable=True,
                editable=True,
                editor="relation",
                default_visible=True,
                width=160,
                group=_BASICS,
            ),
            "company_id": _field(
                "company",
                "relation",
                relation_to="company",
                sortable=True,
                filterable=True,
                editable=True,
                editor="relation",
                default_visible=True,
                width=200,
                group=_BASICS,
            ),
            "primary_contact_id": _field(
                "primary_contact",
                "relation",
                relation_to="person",
                filterable=True,
                editable=True,
                editor="relation",
                group=_BASICS,
            ),
            "amount_minor": _field(
                "amount",
                "money_minor",
                sortable=True,
                filterable=True,
                editable=True,
                editor="money",
                default_visible=True,
                width=140,
                group=_VALUE,
            ),
            "currency": _field("currency", editable=True, editor="text", group=_VALUE),
            # Sponsorship deals (#49): in lists and filters; the record page shows them in
            # its own Sponsring group, for sponsorship pipelines only (no group here).
            "sponsorship_package_id": _field(
                "sponsorship_package",
                "relation",
                relation_to="sponsorship_package",
                sortable=True,
                filterable=True,
            ),
            "season": _field("season", sortable=True, filterable=True),
            "amount_interval": _field(
                "amount_interval",
                "select",
                ("one_time", "monthly", "yearly"),
                filterable=True,
                editable=True,
                editor="select",
                group=_VALUE,
            ),
            "expected_close_date": _field(
                "expected_close_date",
                "date",
                sortable=True,
                filterable=True,
                editable=True,
                editor="date",
                default_visible=True,
                width=140,
                group=_VALUE,
            ),
            "probability": _field(
                "probability",
                sortable=True,
                filterable=True,
                editable=True,
                editor="number",
                default_visible=True,
                width=110,
                group=_VALUE,
            ),
            "owner_user_id": _field(
                "owner",
                "user",
                sortable=True,
                filterable=True,
                editable=True,
                editor="user",
                default_visible=True,
                width=160,
                group=_BASICS,
            ),
            "stage_changed_at": _field("stage_changed_at", "date", sortable=True),
            "closed_at": _field("closed_at", "date", sortable=True, filterable=True),
            # Nästa uppföljning (#93): the earliest open follow-up of the deal, kept by a
            # trigger on follow_ups (migration 0052); set through the follow-up actions.
            "next_follow_up_date": _field(
                "next_follow_up_date",
                "date",
                sortable=True,
                filterable=True,
                default_visible=True,
                width=160,
                due=True,
                empty_condition=OPEN_DEAL_SQL,
            ),
            "lost_reason": _field(
                "lost_reason", "longtext", editable=True, editor="longtext", group=_OTHER
            ),
            "description": _field(
                "description", "longtext", editable=True, editor="longtext", group=_OTHER
            ),
            "created_at": _field("created_at", "date", sortable=True, filterable=True),
            "updated_at": _field("updated_at", "date", sortable=True, filterable=True),
        },
        ownable=Ownable("owner_user_id"),
        parent_refs=(
            ParentRef("company_id", "company"),
            ParentRef("primary_contact_id", "person"),
        ),
        soft_deletable=True,
        generic_trash=True,
    )
)
