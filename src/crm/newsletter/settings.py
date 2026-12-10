"""The organization's newsletter settings (#138): the typed settings section `newsletter`
in `organizations.settings` (#23), so a change is in the organization's history as
`settings.newsletter` and every save writes `org.settings_updated`. Admins only, for
reading too.

`store_consent_ip` (default on, documented in the privacy notice template): a signup's IP
address and user agent are stored as proof of consent (GDPR art. 6.1.c/f) and purged 24
months after the consent ended (crm.worker.jobs.consent_ip_purge).
"""

from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from crm.tenant.context import OrgContext
from crm.tenant.settings import get_org_settings, register_settings_section, update_org_settings
from crm.tenant.tx import Connection

SECTION = "newsletter"


class NewsletterSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    store_consent_ip: bool = True


NEWSLETTER_SETTINGS = register_settings_section(
    SECTION,
    NewsletterSettings,
    read_permission="org.settings.update",
    write_permission="org.settings.update",
)


async def newsletter_settings(conn: Connection, ctx: OrgContext) -> NewsletterSettings:
    settings = await get_org_settings(conn, ctx, SECTION)
    assert isinstance(settings, NewsletterSettings)  # noqa: S101 - registered model
    return settings


async def save_newsletter_settings(
    conn: Connection, ctx: OrgContext, patch: dict[str, Any]
) -> NewsletterSettings:
    saved = await update_org_settings(conn, ctx, SECTION, patch)
    assert isinstance(saved, NewsletterSettings)  # noqa: S101 - registered model
    return saved


async def org_newsletter_settings(conn: Connection, org_id: UUID) -> NewsletterSettings:
    """The settings for work without a member (a signup webhook, a job)."""
    cur = await conn.execute(
        "select settings -> %s as value from organizations where id = %s", (SECTION, org_id)
    )
    row = await cur.fetchone()
    stored = row["value"] if row and isinstance(row["value"], dict) else {}
    return NewsletterSettings.model_validate(stored)
