"""The platform admin: the operator who may create organizations (#28).

Identified only by immutable user ids in `PLATFORM_ADMIN_USER_IDS` (server env file),
**never by email**: in a multi-tenant Entra app any tenant admin can set the email claim.
Being platform admin is not an organization role and grants no access to any
organization's data; that still needs a membership (`get_org_context`).
"""

from uuid import UUID

from crm.core.config import Settings


def is_platform_admin(user_id: UUID, settings: Settings) -> bool:
    return user_id in settings.platform_admin_ids
