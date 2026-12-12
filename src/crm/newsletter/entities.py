"""Newsletter consent in the registries (#138).

- Entity `marketing_consent`: history labels (the trigger of the migration writes the
  history; never the IP address, user agent or hash).
- The contact's timeline: a consent's creation and status changes ("Anmälde sig till
  nyhetsbrevet", "Bekräftade prenumeration", "Avregistrerad från nyhetsbrevet (...)"), and
  the marketing suppressions of the contact's addresses ("Spärrad för utskick (...)").
- Merges (#62): a merged contact's consents move to the survivor.
"""

from typing import Any

from psycopg import sql

from crm.core.config import get_settings
from crm.core.errors import ApiError
from crm.entities.registry import REGISTRY, DeferredSQL, EntityType, FieldSpec
from crm.gdpr.email_hash import SuppressionKeyMissing
from crm.kunder.timeline_children import (
    ChildEvent,
    Description,
    register_child_items,
    register_child_timeline_source,
)
from crm.merge.registry import Relation, register_relation
from crm.newsletter.eligibility import hashes_of
from crm.newsletter.status import STATUSES as STATUSES_FOR_LISTS
from crm.newsletter.status import status_sql
from crm.newsletter.terms import BASES, CHANNEL, REASONS, SOURCES, STATUSES, WITHDRAWAL_SOURCES
from crm.timeline.sources import Connection, SourceQuery, TimelineItem

ENTITY = "marketing_consent"
_F = "fields.marketing_consent"

MARKETING_CONSENT = REGISTRY.register(
    EntityType(
        entity_type=ENTITY,
        table="marketing_consents",
        label_key="entities.marketing_consent",
        display_sql="channel",
        # The consent UI is #139; until then a consent has no page of its own.
        href_template="/o/{org_slug}/people",
        fields={
            "person_id": FieldSpec(f"{_F}.person", "relation", relation_to="person"),
            "email": FieldSpec(f"{_F}.email", "text"),
            "channel": FieldSpec(f"{_F}.channel", "select", (CHANNEL,)),
            "basis": FieldSpec(f"{_F}.basis", "select", BASES),
            "status": FieldSpec(f"{_F}.status", "select", STATUSES),
            "source": FieldSpec(f"{_F}.source", "select", SOURCES),
            "source_detail": FieldSpec(f"{_F}.source_detail", "text"),
            "consent_text": FieldSpec(f"{_F}.consent_text", "longtext"),
            "consent_text_version": FieldSpec(f"{_F}.consent_text_version", "text"),
            "requested_at": FieldSpec(f"{_F}.requested_at", "date"),
            "confirmed_at": FieldSpec(f"{_F}.confirmed_at", "date"),
            "withdrawn_at": FieldSpec(f"{_F}.withdrawn_at", "date"),
            "withdrawal_source": FieldSpec(f"{_F}.withdrawal_source", "select", WITHDRAWAL_SOURCES),
            "expired_at": FieldSpec(f"{_F}.expired_at", "date"),
            "customer_since": FieldSpec(f"{_F}.customer_since", "date"),
            "opt_out_offered_at_collection": FieldSpec(
                f"{_F}.opt_out_offered_at_collection", "boolean"
            ),
            "attested_by_user_id": FieldSpec(f"{_F}.attested_by", "user"),
        },
    )
)


# --- the contact's timeline ------------------------------------------------------------------


def _created_key(row: dict[str, Any]) -> str:
    if row.get("basis") == "existing_customer":
        return "newsletter.child.existingCustomerSet"
    if row.get("status") == "confirmed":
        return "newsletter.child.consentConfirmed"
    return "newsletter.child.consentRequested"


async def _describe_consent(conn: Connection, event: ChildEvent) -> Description | None:
    if event.change is not None:
        _field, old, new = event.change
        params = {"from": str(old or ""), "to": str(new or "")}
        if new == "confirmed":
            return Description("newsletter.child.consentConfirmed", params)
        if new == "expired":
            return Description("newsletter.child.consentExpired", params)
        if new == "withdrawn":
            source = event.child.get("withdrawal_source")
            if event.child.get("basis") == "existing_customer" and source == "crm_manual":
                return Description("newsletter.child.existingCustomerEnded", params)
            if source in WITHDRAWAL_SOURCES:
                return Description(f"newsletter.child.consentWithdrawn.{source}", params)
        return None
    if event.action == "created":
        row = event.snapshot or event.child
        return Description(_created_key(row), {"from": "", "to": str(row.get("status") or "")})
    return None


register_child_timeline_source(ENTITY, "person", "person_id", _describe_consent, fields=("status",))


# What the newsletter service reported (#141) shows as "Nyhetsbrevssynk" (#139); the ESP
# sync job also writes its history with this source.
NEWSLETTER_SYNC = "newsletter_sync"


def _item_source(member: Any, suppression_source: str) -> str:
    if member:
        return "ui"
    return NEWSLETTER_SYNC if suppression_source.startswith("esp_") else "system"


async def _suppression_items(query: SourceQuery) -> list[TimelineItem]:
    """The suppressions of the contact's addresses (live or removed), newest first."""
    cur = await query.conn.execute(
        "select email from person_emails where organization_id = %s and person_id = %s",
        (query.organization_id, query.entity_id),
    )
    addresses = [row["email"] for row in await cur.fetchall()]
    try:
        hashes = hashes_of(get_settings(), query.organization_id, addresses)
    except SuppressionKeyMissing:
        return []
    if not hashes:
        return []
    params: list[Any] = [query.organization_id, hashes]
    before = sql.SQL("")
    if query.before:
        before = sql.SQL(" and (created_at, id) < (%s, %s)")
        params += list(query.before)
    params.append(query.limit)
    cur = await query.conn.execute(
        sql.SQL(
            "select id, reason, source, created_at, created_by_user_id"
            " from marketing_suppressions"
            " where organization_id = %s and email_hash = any(%s){before}"
            " order by created_at desc, id desc limit %s"
        ).format(before=before),
        params,
    )
    items = []
    for row in await cur.fetchall():
        if row["reason"] not in REASONS:
            continue
        member = row["created_by_user_id"]
        items.append(
            TimelineItem(
                kind="child",
                id=row["id"],
                occurred_at=row["created_at"],
                actor_type="user" if member else "system",
                actor_user_id=member,
                source=_item_source(member, row["source"]),
                payload={
                    "child_entity_type": "marketing_suppression",
                    "child_id": str(row["id"]),
                    "action": "created",
                    "message_key": f"newsletter.child.suppressed.{row['reason']}",
                    "params": {},
                },
            )
        )
    return items


register_child_items("person", _suppression_items)


# --- merges (#62) --------------------------------------------------------------------------

register_relation(
    Relation(
        "marketing_consents",
        "person_id",
        "person",
        live_condition="status in ('pending', 'confirmed')",
    )
)


# --- the contact's newsletter status in lists (#139) ----------------------------------------


async def _status_sql(conn: Connection, ctx: Any) -> sql.Composable:
    try:
        return await status_sql(conn, get_settings(), ctx.org.id)
    except SuppressionKeyMissing:
        raise ApiError(503, "newsletter_not_configured") from None


# "Nyhetsbrev": a column and a filter on Kontaktpersoner. The row's value comes from
# `people.present` (crm.newsletter.status.summaries); the filter's SQL is resolved per
# request because suppressions are keyed hashes the database cannot match by itself.
REGISTRY.add_field(
    "person",
    "newsletter_status",
    FieldSpec(
        "fields.person.newsletter_status",
        "select",
        options=STATUSES_FOR_LISTS,
        filterable=True,
        width=200,
        computed=True,
        # Every contact has a status ("none" included): "är tom" would never match.
        always_set=True,
        sql_expr=DeferredSQL(_status_sql),
    ),
)
