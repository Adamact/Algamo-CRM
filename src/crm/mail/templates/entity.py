"""The email template entity (#72) in the registry: history labels on the timeline (#22),
soft delete, restore and the Papperskorg (#21)."""

from crm.entities.registry import REGISTRY, EntityType, FieldSpec

ENTITY = "email_template"
TABLE = "email_templates"
PURPOSES = ("outreach", "follow_up", "reply", "other", "quote", "quote_reminder")
LANGUAGES = ("sv", "en")

_F = "fields.email_template"

EMAIL_TEMPLATE = REGISTRY.register(
    EntityType(
        entity_type=ENTITY,
        table=TABLE,
        label_key="entities.email_template",
        display_sql="name",
        href_template="/o/{org_slug}/settings/email-templates?mall={id}",
        fields={
            "name": FieldSpec(f"{_F}.name", "text"),
            "purpose": FieldSpec(f"{_F}.purpose", "select", PURPOSES),
            "attempt_number": FieldSpec(f"{_F}.attempt_number", "text"),
            "language": FieldSpec(f"{_F}.language", "select", LANGUAGES),
            "subject": FieldSpec(f"{_F}.subject", "text"),
            "body": FieldSpec(f"{_F}.body", "longtext"),
            "is_default": FieldSpec(f"{_F}.is_default", "boolean"),
        },
        soft_deletable=True,
        generic_trash=True,
    )
)
