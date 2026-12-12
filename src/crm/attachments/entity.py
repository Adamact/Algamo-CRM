"""The attachment entity (#122) in the registry: history labels for a quote's PDF
versions. The storage path and the file's key are never part of the history."""

from crm.entities.registry import REGISTRY, EntityType, FieldSpec
from crm.security.keyring import register_encrypted_column

ENTITY = "attachment"
TABLE = "attachments"

_F = "fields.attachment"

# The file's own key, encrypted with the keyring and bound to the row: rotated by
# `crm secrets-reencrypt` like every other encrypted column.
FILE_KEY = register_encrypted_column(TABLE, "id", "key_enc")

ATTACHMENT = REGISTRY.register(
    EntityType(
        entity_type=ENTITY,
        table=TABLE,
        label_key="entities.attachment",
        display_sql="file_name",
        # An attachment has no page of its own; the quote's panel shows it.
        href_template="/o/{org_slug}/quotes",
        fields={
            "file_name": FieldSpec(f"{_F}.file_name", "text"),
            "version": FieldSpec(f"{_F}.version", "text"),
            "size_bytes": FieldSpec(f"{_F}.size_bytes", "text"),
        },
    )
)
