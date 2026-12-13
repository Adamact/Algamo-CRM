"""Notification types, the link rule and the two entities (#96).

A notification's text is rendered by the app from `type` + `params` (counts only) and the
names read at display time, so the same row shows in every UI language.
"""

import re
from typing import Final, Literal, get_args

from crm.entities.registry import REGISTRY, EntityType, FieldSpec

NotificationType = Literal[
    "task_assigned",
    "task_due",
    "reply_received",
    "follow_ups_reassigned",
    "final_review_due",
    "daily_summary",
    # An admin's notice that the dispatcher turned a webhook off (#137).
    "webhook_disabled",
    # A contact's owner's notice of a newsletter spam complaint (#142).
    "newsletter_complaint",
]
TYPES: Final[tuple[str, ...]] = get_args(NotificationType)

# Records a notification may point at; their names are read when it is shown.
EntityKind = Literal["company", "person", "deal", "task", "webhook_endpoint"]
ENTITY_KINDS: Final[tuple[str, ...]] = get_args(EntityKind)

MAX_LINK_PATH = 500
_BAD_LINK_CHARACTERS = re.compile(r"[\\\s\x00-\x1f\x7f]")


class InvalidLinkPath(ValueError):
    """Not a path inside the organization: absolute and protocol-relative URLs, backslashes
    (which browsers read as slashes) and whitespace are refused."""


def check_link_path(path: str) -> str:
    """`path` if it is a relative app path ("/follow-ups", "/people/<id>"); the app puts it
    under /o/<slug>. The database checks the same rule (migration 0054)."""
    if (
        not path.startswith("/")
        or path.startswith("//")
        or _BAD_LINK_CHARACTERS.search(path)
        or len(path) > MAX_LINK_PATH
    ):
        raise InvalidLinkPath(f"not an app path: {path!r}")
    return path


NOTIFICATION = REGISTRY.register(
    EntityType(
        entity_type="notification",
        table="notifications",
        label_key="entities.notification",
        display_sql="type",
        href_template="/o/{org_slug}/follow-ups",
        fields={
            "read_at": FieldSpec("fields.notification.read_at", "text"),
        },
        # The table has deleted_at (R4) but no app flow deletes notifications: they are not
        # in Papperskorg. A member's own notifications: nobody else sees their history.
        private_rows=("true", "recipient_user_id"),
    )
)

NOTIFICATION_PREFERENCE = REGISTRY.register(
    EntityType(
        entity_type="notification_preference",
        table="notification_preferences",
        label_key="entities.notification_preference",
        display_sql="type",
        href_template="/o/{org_slug}/settings/notifications",
        fields={
            "type": FieldSpec("fields.notification_preference.type", "select", TYPES),
            "enabled": FieldSpec("fields.notification_preference.enabled", "boolean"),
        },
    )
)
