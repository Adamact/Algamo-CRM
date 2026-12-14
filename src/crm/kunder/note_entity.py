"""Notes in the registry and on timelines (#40).

- Entity `note` (Anteckning) and `note_link`.
- Timeline source `note`: "Anna skrev en anteckning: {titel eller första raden}" on every
  record the note is linked to, at the note's created_at.
- Timeline source `related`: what happens to a company's contacts and deals shows on the
  company (and a contact's deals on the contact), labelled with its source record. A
  contact moving between companies shows "lämnade företaget" on the old one and
  "kopplades till företaget" on the new one.
"""

from typing import Any
from uuid import UUID

from psycopg import sql

from crm.entities.registry import REGISTRY, EntityType, FieldSpec
from crm.kunder.prosemirror import first_line
from crm.timeline.service import resolve_records
from crm.timeline.sources import SourceQuery, TimelineItem, register_timeline_source

ENTITY = "note"
TABLE = "notes"
LINK_COLUMNS = {"company": "company_id", "person": "person_id", "deal": "deal_id"}

# Related ids are capped; above it the newest-changed ones are used (the UI says so).
RELATED_CAP = 500
# Bookkeeping fields that would only repeat another change on the same row.
SKIP_FIELDS = ("stage_changed_at", "outreach_status_changed_at", "closed_at")

NOTE = REGISTRY.register(
    EntityType(
        entity_type=ENTITY,
        table=TABLE,
        label_key="entities.note",
        display_sql="coalesce(nullif(title, ''), left(body_text, 80))",
        href_template="/o/{org_slug}/companies",
        fields={
            "title": FieldSpec("fields.note.title", "text"),
            "body_text": FieldSpec("fields.note.body_text", "longtext"),
        },
        soft_deletable=True,
        generic_trash=True,
    )
)

NOTE_LINK = REGISTRY.register(
    EntityType(
        entity_type="note_link",
        table="note_links",
        label_key="entities.note_link",
        display_sql="note_id::text",
        href_template="/o/{org_slug}/companies",
        fields={
            "note_id": FieldSpec("fields.note_link.note", "relation", relation_to="note"),
            "company_id": FieldSpec("fields.note_link.company", "relation", relation_to="company"),
            "person_id": FieldSpec("fields.note_link.person", "relation", relation_to="person"),
            "deal_id": FieldSpec("fields.note_link.deal", "relation", relation_to="deal"),
        },
    )
)


def _before(query: SourceQuery, occurred: str, row_id: str) -> tuple[sql.Composable, list[Any]]:
    if query.before is None:
        return sql.SQL(""), []
    return (
        sql.SQL(" and ({}, {}) < (%s, %s)").format(sql.SQL(occurred), sql.SQL(row_id)),
        list(query.before),
    )


async def load_notes(query: SourceQuery) -> list[TimelineItem]:
    column = LINK_COLUMNS.get(query.entity_type)
    if column is None:
        return []
    before, before_params = _before(query, "n.created_at", "n.id")
    cur = await query.conn.execute(
        sql.SQL(
            "select n.id, n.created_at, n.title, n.body_text, n.created_by_user_id,"
            # Where the note was written: "Anna via Claude" for the connector (#391).
            " (select e.source from record_events e where e.organization_id = n.organization_id"
            " and e.entity_type = 'note' and e.entity_id = n.id and e.action = 'created'"
            " order by e.occurred_at, e.id limit 1) as source"
            " from notes n join note_links l"
            " on l.note_id = n.id and l.organization_id = n.organization_id"
            " where l.organization_id = %s and l.{column} = %s and l.deleted_at is null"
            " and n.deleted_at is null"
        ).format(column=sql.Identifier(column))
        + before
        + sql.SQL(" order by n.created_at desc, n.id desc limit %s"),
        [query.organization_id, query.entity_id, *before_params, query.limit],
    )
    return [
        TimelineItem(
            kind="note",
            id=row["id"],
            occurred_at=row["created_at"],
            actor_type="user" if row["created_by_user_id"] else "system",
            actor_user_id=row["created_by_user_id"],
            source=row["source"] or "ui",
            payload={
                "note_id": str(row["id"]),
                "title": row["title"],
                "preview": first_line(row["body_text"]),
            },
        )
        for row in await cur.fetchall()
    ]


async def _related_ids(query: SourceQuery) -> tuple[dict[str, list[UUID]], bool]:
    """The related records' ids per entity type, newest-changed first, capped."""
    conn, org, record = query.conn, query.organization_id, query.entity_id
    targets: dict[str, list[UUID]] = {}
    capped = False
    plans = (
        [("person", "people", "company_id"), ("deal", "deals", "company_id")]
        if query.entity_type == "company"
        else [("deal", "deals", "primary_contact_id")]
        if query.entity_type == "person"
        else []
    )
    for entity_type, table, column in plans:
        cur = await conn.execute(
            sql.SQL(
                "select id from {table} where organization_id = %s and {column} = %s"
                " order by updated_at desc limit %s"
            ).format(table=sql.Identifier(table), column=sql.Identifier(column)),
            (org, record, RELATED_CAP + 1),
        )
        ids = [row["id"] for row in await cur.fetchall()]
        capped = capped or len(ids) > RELATED_CAP
        targets[entity_type] = ids[:RELATED_CAP]
    return targets, capped


async def load_related(query: SourceQuery) -> list[TimelineItem]:
    if query.entity_type not in ("company", "person"):
        return []
    targets, capped = await _related_ids(query)
    conditions: list[sql.Composable] = []
    params: list[Any] = [query.organization_id]
    for entity_type, ids in targets.items():
        if not ids:
            continue
        condition = sql.SQL("(e.entity_type = %s and e.entity_id = any(%s)")
        params += [entity_type, ids]
        if query.entity_type == "person":
            # A contact's deals: their stage changes and created/deleted/restored.
            condition += sql.SQL(" and (e.action <> 'updated' or e.field = 'stage_id')")
        conditions.append(condition + sql.SQL(")"))
    if query.entity_type == "company":
        # Contacts who left this company (no longer found by company_id).
        conditions.append(
            sql.SQL(
                "(e.entity_type = 'person' and e.field = 'company_id' and e.old_value = %s::jsonb)"
            )
        )
        params.append(f'"{query.entity_id}"')
    if not conditions:
        return []
    before, before_params = _before(query, "e.occurred_at", "e.id")
    cur = await query.conn.execute(
        sql.SQL(
            "select e.id, e.occurred_at, e.entity_type, e.entity_id, e.action, e.field,"
            " e.old_value, e.new_value, e.actor_type, e.actor_user_id, e.source"
            " from record_events e where e.organization_id = %s and ({conditions})"
            " and (e.field is null or e.field <> all(%s))"
        ).format(conditions=sql.SQL(" or ").join(conditions))
        + before
        + sql.SQL(" order by e.occurred_at desc, e.id desc limit %s"),
        [*params, list(SKIP_FIELDS), *before_params, query.limit],
    )
    rows = await cur.fetchall()
    sources = await resolve_records(
        query.conn,
        query.organization_id,
        {
            entity_type: {r["entity_id"] for r in rows if r["entity_type"] == entity_type}
            for entity_type in ("person", "deal")
        },
    )
    labels = await _relation_labels(query, rows)
    items = []
    for row in rows:
        source = sources.get(row["entity_id"], {})
        relation = None
        if row["field"] == "company_id" and query.entity_type == "company":
            company = str(query.entity_id)
            relation = (
                "joined"
                if str(row["new_value"]) == company
                else "left"
                if str(row["old_value"]) == company
                else None
            )
        items.append(
            TimelineItem(
                kind="related",
                id=row["id"],
                occurred_at=row["occurred_at"],
                actor_type=row["actor_type"],
                actor_user_id=row["actor_user_id"],
                source=row["source"],
                payload={
                    "source_entity_type": row["entity_type"],
                    "source_id": str(row["entity_id"]),
                    "source_name": source.get("name"),
                    "source_deleted": bool(source.get("deleted")),
                    "action": row["action"],
                    "field": row["field"],
                    "old": row["old_value"],
                    "new": row["new_value"],
                    "old_label": labels.get(str(row["old_value"])),
                    "new_label": labels.get(str(row["new_value"])),
                    "relation": relation,
                    "capped": capped,
                },
            )
        )
    return items


async def _relation_labels(query: SourceQuery, rows: list[Any]) -> dict[str, str]:
    """Names for relation values in the rows (a deal's stage, a contact's company)."""
    wanted: dict[str, set[UUID]] = {}
    for row in rows:
        if not row["field"]:
            continue
        spec = REGISTRY.get(row["entity_type"]).field_spec(row["field"])
        if spec is None or spec.relation_to is None:
            continue
        for value in (row["old_value"], row["new_value"]):
            try:
                wanted.setdefault(spec.relation_to, set()).add(UUID(str(value)))
            except ValueError:
                continue
    found = await resolve_records(query.conn, query.organization_id, wanted)
    return {str(k): v["name"] for k, v in found.items() if v.get("name")}


register_timeline_source("note", load_notes)
register_timeline_source("related", load_related)
