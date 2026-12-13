"""The contact person (Kontaktperson) entity (#36): registry entry, outreach statuses per
template and the e-mail and tag events on a person's history."""

from uuid import UUID

from psycopg import sql

from crm.entities.registry import (
    REGISTRY,
    EntityType,
    FieldSpec,
    OrgOptions,
    Ownable,
    ParentRef,
)
from crm.kunder.options import OptionSeed, seed_options
from crm.kunder.templates import register_template_part
from crm.kunder.timeline_children import (
    ChildEvent,
    Description,
    register_child_timeline_source,
)
from crm.tenant.tx import Connection

ENTITY = "person"
TABLE = "people"

# "Förnamn Efternamn", falling back to the primary e-mail address.
DISPLAY_SQL = (
    "coalesce(nullif(btrim(concat_ws(' ', people.first_name, people.last_name)), ''),"
    " (select e.email from person_emails e where e.person_id = people.id"
    " and e.is_primary and e.deleted_at is null limit 1))"
)

_F = "fields.person"
_BASICS = "people.groups.basics"
_CONTACT = "people.groups.contact"
_OTHER = "people.groups.other"


def _field(
    name: str, type_: str = "text", options: tuple[str, ...] | None = None, **extra: object
) -> FieldSpec:
    return FieldSpec(f"{_F}.{name}", type_, options, **extra)  # type: ignore[arg-type]


PERSON = REGISTRY.register(
    EntityType(
        entity_type=ENTITY,
        table=TABLE,
        label_key="entities.person",
        display_sql=DISPLAY_SQL,
        href_template="/o/{org_slug}/people/{id}",
        fields={
            "first_name": _field(
                "first_name",
                sortable=True,
                filterable=True,
                editable=True,
                editor="text",
                default_visible=True,
                width=140,
                group=_BASICS,
            ),
            "last_name": _field(
                "last_name",
                sortable=True,
                filterable=True,
                editable=True,
                editor="text",
                default_visible=True,
                width=160,
                group=_BASICS,
            ),
            "job_title": _field(
                "job_title",
                sortable=True,
                filterable=True,
                editable=True,
                editor="text",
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
            "outreach_status": _field(
                "outreach_status",
                "select",
                org_options=OrgOptions("person", "outreach_status"),
                sortable=True,
                filterable=True,
                editable=True,
                editor="select",
                default_visible=True,
                width=150,
                group=_BASICS,
            ),
            "outreach_status_changed_at": _field("outreach_status_changed_at", "date"),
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
            "phone": _field("phone", editable=True, editor="phone", group=_CONTACT),
            "mobile_phone": _field("mobile_phone", editable=True, editor="phone", group=_CONTACT),
            "linkedin_url": _field("linkedin_url", editable=True, editor="url", group=_CONTACT),
            "preferred_language": _field(
                "preferred_language",
                "select",
                ("sv", "en"),
                filterable=True,
                editable=True,
                editor="select",
                group=_CONTACT,
            ),
            "description": _field(
                "description", "longtext", editable=True, editor="longtext", group=_OTHER
            ),
            "last_contacted_at": _field(
                "last_contacted_at",
                "date",
                sortable=True,
                filterable=True,
                default_visible=True,
                width=150,
            ),
            # Nästa uppföljning (#93): the earliest open follow-up, kept by a trigger on
            # follow_ups (migration 0052); set on the record page through the follow-up
            # actions, never edited as a field.
            "next_follow_up_date": _field(
                "next_follow_up_date",
                "date",
                sortable=True,
                filterable=True,
                default_visible=True,
                width=160,
                due=True,
            ),
            "created_at": _field("created_at", "date", sortable=True, filterable=True),
            "updated_at": _field("updated_at", "date", sortable=True, filterable=True),
            # Privacy (#111): edited through PUT /people/{id}/privacy, shown in the
            # record page's "Integritet" section; filters "Rättslig grund", "Kontakta
            # inte" and "Ej informerad" (privacy_info_provided_at is empty).
            "legal_basis": _field(
                "legal_basis",
                "select",
                ("legitimate_interest", "contract", "consent", "legal_obligation", "other"),
                sortable=True,
                filterable=True,
                width=170,
            ),
            "legal_basis_note": _field("legal_basis_note", "longtext"),
            "data_source": _field(
                "data_source",
                "select",
                ("manual", "import", "email", "web_form", "referral", "event", "other"),
                sortable=True,
                filterable=True,
                width=160,
            ),
            "data_source_detail": _field("data_source_detail"),
            "collected_at": _field("collected_at", "date", sortable=True, filterable=True),
            "privacy_info_provided_at": _field(
                "privacy_info_provided_at", "date", sortable=True, filterable=True, width=150
            ),
            "do_not_contact": _field(
                "do_not_contact", "boolean", sortable=True, filterable=True, width=130
            ),
            "objected_at": _field("objected_at", "date", sortable=True, filterable=True),
            "objection_note": _field("objection_note", "longtext"),
            # Gallring (#117): set by the nightly scan and by an admin's "Behåll".
            "retention_flagged_at": _field("retention_flagged_at", "date"),
            "retention_keep_until": _field("retention_keep_until", "date"),
            "retention_keep_reason": _field("retention_keep_reason"),
        },
        ownable=Ownable("owner_user_id"),
        parent_refs=(ParentRef("company_id", "company"),),
        soft_deletable=True,
        generic_trash=True,
    )
)

# Lists and filters (#38); `t` is the list query's alias for people.
REGISTRY.add_field(
    ENTITY,
    "full_name",
    FieldSpec(
        "fields.person.full_name",
        "text",
        sortable=True,
        filterable=True,
        default_visible=True,
        width=220,
        computed=True,
        # "Förnamn Efternamn", or the primary e-mail for a person without a name.
        sql_expr=sql.SQL(
            "coalesce(nullif(btrim(concat_ws(' ', t.first_name, t.last_name)), ''),"
            " (select e.email from person_emails e where e.person_id = t.id"
            " and e.is_primary and e.deleted_at is null limit 1))"
        ),
    ),
)
REGISTRY.add_field(
    ENTITY,
    "primary_email",
    FieldSpec(
        "fields.person.primary_email",
        "text",
        sortable=True,
        filterable=True,
        default_visible=True,
        width=220,
        computed=True,
        sql_expr=sql.SQL(
            "(select e.email from person_emails e where e.person_id = t.id"
            " and e.is_primary and e.deleted_at is null limit 1)"
        ),
    ),
)
REGISTRY.add_field(
    ENTITY,
    "tags",
    FieldSpec(
        "fields.person.tags",
        "tags",
        filterable=True,
        width=180,
        computed=True,
        sql_expr=sql.SQL(
            "(select string_agg(tg.name, ', ' order by tg.name) from person_tags l"
            " join tags tg on tg.id = l.tag_id and tg.organization_id = l.organization_id"
            " where l.person_id = t.id and l.deleted_at is null and tg.deleted_at is null)"
        ),
    ),
)

PERSON_EMAIL = REGISTRY.register(
    EntityType(
        entity_type="person_email",
        table="person_emails",
        label_key="entities.person_email",
        display_sql="email",
        href_template="/o/{org_slug}/people/{id}",
        fields={
            "email": FieldSpec("fields.person_email.email", "text"),
            "is_primary": FieldSpec("fields.person_email.is_primary", "boolean"),
            "label": FieldSpec("fields.person_email.label", "select", ("work", "personal")),
        },
        unique_constraints={"person_emails_organization_email_key": ("email",)},
    )
)

PERSON_TAG = REGISTRY.register(
    EntityType(
        entity_type="person_tag",
        table="person_tags",
        label_key="entities.person_tag",
        display_sql="(select t.name from tags t where t.id = person_tags.tag_id)",
        href_template="/o/{org_slug}/people/{id}",
        fields={
            "person_id": FieldSpec("fields.person_tag.person", "relation", relation_to="person"),
            "tag_id": FieldSpec("fields.person_tag.tag", "relation", relation_to="tag"),
        },
    )
)


async def _describe_email(conn: Connection, event: ChildEvent) -> Description | None:
    keys = {
        "created": "kunder.child.emailAdded",
        "restored": "kunder.child.emailAdded",
        "deleted": "kunder.child.emailRemoved",
    }
    if event.action not in keys:
        return None
    return Description(keys[event.action], {"email": event.child["email"]})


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


register_child_timeline_source("person_email", ENTITY, "person_id", _describe_email)
register_child_timeline_source("person_tag", ENTITY, "person_id", _describe_tag)


# --- outreach statuses (sv labels; the org may rename them, #46) -------------------------

_FIRST = [
    # Set programmatically by MAIL/FUP, so they can never be deactivated.
    OptionSeed("not_contacted", "Ej kontaktad", is_default=True, is_system=True),
    OptionSeed("contacted", "Kontaktad", is_system=True),
    OptionSeed("replied", "Har svarat", is_system=True),
    OptionSeed("meeting_booked", "Möte bokat"),
]

OUTREACH = {
    "sales_b2b": [
        *_FIRST,
        OptionSeed("demo_done", "Demo genomförd"),
        # A status only: the offer itself is a deal stage (R7).
        OptionSeed("quote_sent", "Offert skickad"),
        OptionSeed("customer", "Kund"),
        OptionSeed("not_interested", "Ej intresserad"),
    ],
    "sponsorship": [
        *_FIRST,
        OptionSeed("sponsor", "Sponsor"),
        OptionSeed("not_interested", "Ej intresserad"),
    ],
    "empty": [
        *_FIRST,
        OptionSeed("quote_sent", "Offert skickad"),
        OptionSeed("customer", "Kund"),
        OptionSeed("not_interested", "Ej intresserad"),
    ],
}


def _part(template: str):  # type: ignore[no-untyped-def]
    async def seed(conn: Connection, org_id: UUID) -> None:
        await seed_options(
            conn, org_id, "person", "outreach_status", OUTREACH[template], system=True
        )

    return seed


for _template in OUTREACH:
    register_template_part(_template, _part(_template))
