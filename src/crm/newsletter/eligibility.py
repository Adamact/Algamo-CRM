"""Who may be in a newsletter audience or a batch draft (#138): the single source of truth
that the newsletter sync (#141) and batch outreach drafts (#144) use. Nothing here sends
anything (R1).

- `is_suppressed(conn, settings, org_id, email)`: the open marketing suppression of the
  address, or None.
- `newsletter_audience_sql(org_id)`: a `psycopg.sql.Composed` subquery of
  `(person_id, email)`:

      cur = await conn.execute(sql.SQL("select count(*) from ({}) a").format(
          newsletter_audience_sql(org_id)))

  A contact is in it only if they have a primary address, are neither soft-deleted nor
  merged away nor "Kontakta inte", the address is under no open suppression, and they
  have a confirmed double opt-in for that address, or an existing-customer consent for it
  while their company is still a customer. A legal basis on the contact alone
  ("Berättigat intresse") never puts anyone in it: cold prospects get no newsletter.
- `batch_draft_skip_reason(conn, settings, org_id, person_id)`: `deleted`,
  `do_not_contact`, `not_interested`, `no_email`, `suppressed` or None.

Run in an organization's transaction (row-level security); every query also filters by
the organization (R3).

The audience matches the consent to the contact by its address: the consent records the
address the person confirmed (or the customer gave), and it counts only while that is
still the contact's primary address. Its keyed hash is then the primary address's hash,
so the suppression check needs no key inside the database.
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from psycopg import sql

from crm.core.config import Settings
from crm.gdpr.email_hash import email_hash
from crm.newsletter.terms import CHANNEL, CUSTOMER_STATUSES, NOT_INTERESTED
from crm.tenant.tx import Connection


@dataclass(frozen=True)
class SuppressionInfo:
    id: UUID
    reason: str
    source: str
    created_at: datetime


def customer_condition(company: sql.Composable) -> sql.Composed:
    """Trusted SQL: the company (an expression for its row alias, e.g. `c`) is a customer:
    a live company with a customer status or a won deal."""
    statuses = sql.SQL(", ").join(sql.Literal(s) for s in CUSTOMER_STATUSES)
    return sql.SQL(
        "({c}.deleted_at is null and ({c}.status in ({statuses}) or exists ("
        " select 1 from deals d join pipeline_stages s"
        " on s.organization_id = d.organization_id and s.id = d.stage_id"
        " where d.organization_id = {c}.organization_id and d.company_id = {c}.id"
        " and d.deleted_at is null and s.category = 'won')))"
    ).format(c=company, statuses=statuses)


_AUDIENCE = """
select p.id as person_id, e.email
from people p
join person_emails e
  on e.organization_id = p.organization_id and e.person_id = p.id
 and e.is_primary and e.deleted_at is null
join marketing_consents mc
  on mc.organization_id = p.organization_id and mc.person_id = p.id
 and mc.channel = {channel} and mc.status = 'confirmed' and mc.email = e.email
where p.organization_id = {org}
  and p.deleted_at is null and p.merged_into_id is null
  and not p.do_not_contact
  and not exists (
      select 1 from marketing_suppressions ms
      where ms.organization_id = mc.organization_id and ms.email_hash = mc.email_hash
        and ms.lifted_at is null)
  and (mc.basis = 'double_opt_in'
       or (mc.basis = 'existing_customer' and exists (
           select 1 from companies c
           where c.organization_id = p.organization_id and c.id = p.company_id
             and {customer})))
"""


def newsletter_audience_sql(org_id: UUID) -> sql.Composed:
    """The audience of the organization's newsletter as a subquery of
    `(person_id, email)`. Values are literals, so it composes into any query."""
    return sql.SQL(_AUDIENCE).format(  # type: ignore[arg-type] - a constant, not input
        channel=sql.Literal(CHANNEL),
        org=sql.Literal(org_id),
        customer=customer_condition(sql.Identifier("c")),
    )


async def is_customer(conn: Connection, org_id: UUID, company_id: UUID | None) -> bool:
    if company_id is None:
        return False
    cur = await conn.execute(
        sql.SQL(
            "select 1 from companies c where c.organization_id = %s and c.id = %s and {}"
        ).format(customer_condition(sql.Identifier("c"))),
        (org_id, company_id),
    )
    return await cur.fetchone() is not None


async def open_suppression(
    conn: Connection, org_id: UUID, hashes: list[str]
) -> SuppressionInfo | None:
    """The newest open suppression of any of the hashes."""
    if not hashes:
        return None
    cur = await conn.execute(
        "select id, reason, source, created_at from marketing_suppressions"
        " where organization_id = %s and email_hash = any(%s) and lifted_at is null"
        " order by created_at desc, id desc limit 1",
        (org_id, hashes),
    )
    row = await cur.fetchone()
    if row is None:
        return None
    return SuppressionInfo(row["id"], row["reason"], row["source"], row["created_at"])


async def is_suppressed(
    conn: Connection, settings: Settings, org_id: UUID, email: str
) -> SuppressionInfo | None:
    """The address's open marketing suppression in this organization, or None. A string
    that is not an address is never suppressed. Raises SuppressionKeyMissing on a server
    without GDPR_SUPPRESSION_KEY: without the key nothing can be checked (fail closed)."""
    try:
        value = email_hash(settings, org_id, email)
    except ValueError:
        return None
    return await open_suppression(conn, org_id, [value])


def hashes_of(settings: Settings, org_id: UUID, addresses: list[str]) -> list[str]:
    """One keyed hash per distinct address (strings that are not addresses are skipped)."""
    out: dict[str, None] = {}
    for address in addresses:
        try:
            out[email_hash(settings, org_id, address)] = None
        except ValueError:
            continue
    return list(out)


async def batch_draft_skip_reason(
    conn: Connection, settings: Settings, org_id: UUID, person_id: UUID
) -> str | None:
    """Why a batch draft (#144) leaves the contact out, or None when it may include them.
    A contact that is not in this organization (or was erased) counts as `deleted`. Any
    of the contact's addresses under an open suppression means `suppressed`: whoever
    said no is never contacted in bulk again."""
    cur = await conn.execute(
        "select deleted_at, merged_into_id, do_not_contact, outreach_status from people"
        " where organization_id = %s and id = %s",
        (org_id, person_id),
    )
    person = await cur.fetchone()
    if person is None or person["deleted_at"] is not None or person["merged_into_id"]:
        return "deleted"
    if person["do_not_contact"]:
        return "do_not_contact"
    if person["outreach_status"] == NOT_INTERESTED:
        return "not_interested"
    cur = await conn.execute(
        "select email, is_primary from person_emails where organization_id = %s"
        " and person_id = %s and deleted_at is null",
        (org_id, person_id),
    )
    emails = await cur.fetchall()
    if not any(row["is_primary"] for row in emails):
        return "no_email"
    hashes = hashes_of(settings, org_id, [row["email"] for row in emails])
    if await open_suppression(conn, org_id, hashes) is not None:
        return "suppressed"
    return None
