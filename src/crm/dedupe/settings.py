"""The organization's duplicate settings (#59): the typed settings section `dedupe` in
`organizations.settings` (#23), edited by org admins under Inställningar → Dubbletter
("Domäner som aldrig kopplar ihop företag"). Saving goes through the settings service,
so a change is in the organization's history as `settings.dedupe` and writes
`org.settings_updated` to the audit log.

`ignored_domains` adds to the shared free-mail list (crm.domain.free_mail_domains): a
partner organization's student domain, say. Neither the import planner nor the
duplicate check (#42) ever matches or links companies on these domains.
"""

from collections.abc import Collection
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from crm.domain.contact_fields import FieldInvalid, normalize_domain
from crm.domain.free_mail_domains import is_free_mail_domain
from crm.tenant.context import OrgContext
from crm.tenant.settings import get_org_settings, register_settings_section
from crm.tenant.tx import Connection

MAX_IGNORED_DOMAINS = 200


class DedupeSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ignored_domains: list[str] = Field(default_factory=list, max_length=MAX_IGNORED_DOMAINS)

    @field_validator("ignored_domains")
    @classmethod
    def _domains(cls, value: list[str]) -> list[str]:
        """Each entry as a bare lowercase domain (`https://Stud.Exempel.se/` →
        `stud.exempel.se`), duplicates dropped, in the order given."""
        cleaned: list[str] = []
        for entry in value:
            try:
                domain = normalize_domain(entry)
            except (FieldInvalid, ValueError):
                raise ValueError(f"not a domain: {entry[:100]!r}") from None
            if not domain:
                continue
            domain = domain.lower()
            if domain not in cleaned:
                cleaned.append(domain)
        return cleaned


DEDUPE_SETTINGS = register_settings_section("dedupe", DedupeSettings)


async def dedupe_settings(conn: Connection, ctx: OrgContext) -> DedupeSettings:
    settings = await get_org_settings(conn, ctx, "dedupe")
    assert isinstance(settings, DedupeSettings)  # noqa: S101 - registered model
    return settings


async def ignored_domains_for(conn: Connection, org_id: UUID) -> frozenset[str]:
    """The organization's own ignored domains, for code without a member's context (a
    worker job). Always filtered on the organization as well as by row-level security."""
    cur = await conn.execute(
        "select settings -> 'dedupe' as value from organizations where id = %s", (org_id,)
    )
    row = await cur.fetchone()
    stored: Any = row["value"] if row and isinstance(row["value"], dict) else {}
    return frozenset(DedupeSettings.model_validate(stored).ignored_domains)


def is_ignored_domain(domain: str | None, ignored: Collection[str] = ()) -> bool:
    """A free-mail domain, or one of the organization's ignored domains (also with a
    subdomain): never a company's own domain."""
    if not domain:
        return False
    host = domain.strip().lower().rstrip(".")
    if is_free_mail_domain(host):
        return True
    return any(host == d or host.endswith(f".{d}") for d in ignored)
