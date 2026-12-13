"""The company (Företag) entity (#34): registry entry, seeded options per template and the
tag events on a company's history."""

from psycopg import sql

from crm.entities.registry import REGISTRY, EntityType, FieldSpec, OrgOptions, Ownable
from crm.kunder.options import OptionSeed, seed_options
from crm.kunder.templates import register_template_part
from crm.kunder.timeline_children import (
    ChildEvent,
    Description,
    register_child_timeline_source,
)
from crm.tenant.tx import Connection

ENTITY = "company"
TABLE = "companies"

_F = "fields.company"


def _field(name: str, type_: str = "text", **extra: object) -> FieldSpec:
    return FieldSpec(f"{_F}.{name}", type_, **extra)  # type: ignore[arg-type]


COMPANY = REGISTRY.register(
    EntityType(
        entity_type=ENTITY,
        table=TABLE,
        label_key="entities.company",
        display_sql="name",
        href_template="/o/{org_slug}/companies/{id}",
        fields={
            "name": _field(
                "name",
                sortable=True,
                filterable=True,
                editable=True,
                editor="text",
                default_visible=True,
                width=280,
                group="companies.groups.basics",
            ),
            "org_number": _field(
                "org_number",
                sortable=True,
                filterable=True,
                editable=True,
                editor="orgnr",
                default_visible=True,
                width=130,
                group="companies.groups.basics",
            ),
            "status": _field(
                "status",
                "select",
                org_options=OrgOptions("company", "status"),
                sortable=True,
                filterable=True,
                editable=True,
                editor="select",
                default_visible=True,
                width=140,
                group="companies.groups.basics",
            ),
            "industry": _field(
                "industry",
                "select",
                org_options=OrgOptions("company", "industry"),
                sortable=True,
                filterable=True,
                editable=True,
                editor="select",
                width=140,
                group="companies.groups.basics",
            ),
            "lead_source": _field(
                "lead_source",
                "select",
                org_options=OrgOptions("company", "lead_source"),
                sortable=True,
                filterable=True,
                editable=True,
                editor="select",
                width=160,
                group="companies.groups.lead",
            ),
            "lead_source_detail": _field(
                "lead_source_detail", editable=True, editor="text", group="companies.groups.lead"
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
                group="companies.groups.basics",
            ),
            "domain": _field(
                "domain",
                sortable=True,
                filterable=True,
                editable=True,
                editor="text",
                group="companies.groups.contact",
            ),
            "website_url": _field(
                "website_url", editable=True, editor="url", group="companies.groups.contact"
            ),
            "phone": _field(
                "phone", editable=True, editor="phone", group="companies.groups.contact"
            ),
            "linkedin_url": _field(
                "linkedin_url", editable=True, editor="url", group="companies.groups.contact"
            ),
            "address_line1": _field(
                "address_line1", editable=True, editor="text", group="companies.groups.address"
            ),
            "address_line2": _field(
                "address_line2", editable=True, editor="text", group="companies.groups.address"
            ),
            "postal_code": _field(
                "postal_code", editable=True, editor="text", group="companies.groups.address"
            ),
            "city": _field(
                "city",
                sortable=True,
                filterable=True,
                editable=True,
                editor="text",
                default_visible=True,
                width=140,
                group="companies.groups.address",
            ),
            "country": _field(
                "country",
                filterable=True,
                editable=True,
                editor="text",
                group="companies.groups.address",
            ),
            "description": _field(
                "description",
                "longtext",
                editable=True,
                editor="longtext",
                group="companies.groups.other",
            ),
            "created_at": _field(
                "created_at",
                "date",
                sortable=True,
                filterable=True,
                default_visible=True,
                width=120,
                sql_expr=sql.Identifier("created_at"),
            ),
            "updated_at": _field(
                "updated_at",
                "date",
                sortable=True,
                filterable=True,
                default_visible=True,
                width=140,
            ),
        },
        ownable=Ownable("owner_user_id"),
        unique_constraints={"companies_organization_org_number_key": ("org_number",)},
        soft_deletable=True,
        generic_trash=True,
    )
)

# Taggar in lists and filters (#38); `t` is the list query's alias for companies.
REGISTRY.add_field(
    ENTITY,
    "tags",
    FieldSpec(
        "fields.company.tags",
        "tags",
        filterable=True,
        default_visible=True,
        width=180,
        computed=True,
        sql_expr=sql.SQL(
            "(select string_agg(tg.name, ', ' order by tg.name) from company_tags l"
            " join tags tg on tg.id = l.tag_id and tg.organization_id = l.organization_id"
            " where l.company_id = t.id and l.deleted_at is null and tg.deleted_at is null)"
        ),
    ),
)

COMPANY_TAG = REGISTRY.register(
    EntityType(
        entity_type="company_tag",
        table="company_tags",
        label_key="entities.company_tag",
        display_sql="(select t.name from tags t where t.id = company_tags.tag_id)",
        href_template="/o/{org_slug}/companies/{id}",
        fields={
            "company_id": FieldSpec("fields.company_tag.company", "relation"),
            "tag_id": FieldSpec("fields.company_tag.tag", "relation"),
        },
    )
)


async def _describe_tag(conn: Connection, event: ChildEvent) -> Description | None:
    keys = {
        "created": "kunder.child.tagAdded",
        "restored": "kunder.child.tagAdded",
        "deleted": "kunder.child.tagRemoved",
    }
    cur = await conn.execute("select name from tags where id = %s", (event.child["tag_id"],))
    row = await cur.fetchone()
    if row is None or event.action not in keys:
        return None
    return Description(keys[event.action], {"tag": row["name"]})


register_child_timeline_source("company_tag", ENTITY, "company_id", _describe_tag)


# --- seeded options (sv labels; the org may rename them, #46) ----------------------------

STATUS = {
    "sales_b2b": [
        OptionSeed("lead", "Lead", is_default=True),
        OptionSeed("prospect", "Prospekt"),
        OptionSeed("customer", "Kund"),
        OptionSeed("former_customer", "Tidigare kund"),
        OptionSeed("partner", "Partner"),
        OptionSeed("not_relevant", "Ej aktuell"),
    ],
    "sponsorship": [
        OptionSeed("potential", "Potentiell sponsor", is_default=True),
        OptionSeed("sponsor", "Sponsor"),
        OptionSeed("former_sponsor", "Tidigare sponsor"),
        OptionSeed("not_relevant", "Ej aktuell"),
    ],
    "empty": [
        OptionSeed("prospect", "Möjlig kund", is_default=True, key="possible_customer"),
        OptionSeed("customer", "Kund"),
        OptionSeed("former_customer", "Tidigare kund"),
        OptionSeed("not_relevant", "Ej aktuell"),
    ],
}

INDUSTRY = [
    OptionSeed("wholesale", "Grossist"),
    OptionSeed("manufacturing", "Tillverkning"),
    OptionSeed("property", "Fastighet"),
    OptionSeed("construction", "Bygg"),
    OptionSeed("transport", "Transport"),
    OptionSeed("services", "Tjänsteföretag"),
    OptionSeed("other", "Annat"),
]

LEAD_SOURCE = {
    # Exactly the options and order of the algamo.se contact form.
    "sales_b2b": [
        OptionSeed("google_search", "Google-sökning"),
        OptionSeed("ai_assistant", "ChatGPT eller annan AI-assistent"),
        OptionSeed("fortnox_marketplace", "Fortnox marknadsplats"),
        OptionSeed("linkedin", "LinkedIn"),
        OptionSeed("referral", "Tips från någon"),
        OptionSeed("other", "Annat"),
    ],
    "sponsorship": [
        OptionSeed("referral", "Tips från någon"),
        OptionSeed("linkedin", "LinkedIn"),
        OptionSeed("event", "Mässa/event"),
        OptionSeed("own_research", "Egen research"),
        OptionSeed("previous_season", "Tidigare säsong"),
        OptionSeed("other", "Annat"),
    ],
    "empty": [
        OptionSeed("referral", "Tips från någon"),
        OptionSeed("google_search", "Google-sökning"),
        OptionSeed("other", "Annat"),
    ],
}


def _part(template: str):  # type: ignore[no-untyped-def]
    async def seed(conn: Connection, org_id) -> None:  # type: ignore[no-untyped-def]
        await seed_options(conn, org_id, "company", "status", STATUS[template], system=True)
        await seed_options(conn, org_id, "company", "industry", INDUSTRY, system=True)
        await seed_options(
            conn, org_id, "company", "lead_source", LEAD_SOURCE[template], system=True
        )

    return seed


for _template in STATUS:
    register_template_part(_template, _part(_template))
