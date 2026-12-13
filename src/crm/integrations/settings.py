"""The `integrations` settings section (#129): which integrations an organization may use.

`fortnox_enabled` is a server key: only the platform admin sets it
(`PUT /api/admin/organizations/{org_id}/integrations/fortnox`), never the generic settings
PATCH. While it is false, every Fortnox route of the organization answers 404 and
Inställningar shows no Fortnox page. Members may read the section (to hide the page)."""

from pydantic import BaseModel

from crm.tenant.settings import register_settings_section


class IntegrationSettings(BaseModel):
    fortnox_enabled: bool = False


INTEGRATION_SETTINGS = register_settings_section(
    "integrations", IntegrationSettings, server_keys=frozenset({"fortnox_enabled"})
)
