"""The prepared-email entity (#74) in the registry: history labels for a draft's status
and how it was opened. The text and the addresses are never part of the history."""

from crm.entities.registry import REGISTRY, EntityType, FieldSpec

ENTITY = "email_draft"
TABLE = "email_drafts"
OPEN_METHODS = ("outlook_web", "gmail", "imap_draft", "eml", "mailto", "clipboard")
STATUSES = ("pending", "created", "failed", "sent", "deleted", "abandoned", "unknown")

_F = "fields.email_draft"

EMAIL_DRAFT = REGISTRY.register(
    EntityType(
        entity_type=ENTITY,
        table=TABLE,
        label_key="entities.email_draft",
        display_sql="subject",
        # A draft has no page of its own; the contact's page shows it (#75, #80).
        href_template="/o/{org_slug}/people",
        fields={
            "status": FieldSpec(f"{_F}.status", "select", STATUSES),
            "status_reason": FieldSpec(f"{_F}.status_reason", "text"),
            "open_method": FieldSpec(f"{_F}.open_method", "select", OPEN_METHODS),
            "sent_at": FieldSpec(f"{_F}.sent_at", "date"),
        },
    )
)
