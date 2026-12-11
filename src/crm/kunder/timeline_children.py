"""Child events on the parent's timeline (#35).

Tag links, contact e-mail addresses (#36), sponsorship contributions (#49) and return
obligations (#50) are rows of their own with their own history. Their created, deleted
and restored events also belong on the parent's timeline:

    async def describe(conn, event: ChildEvent) -> Description | None:
        tag = await tag_name(conn, event.child["tag_id"])
        key = {"created": "kunder.child.tagAdded", "deleted": "kunder.child.tagRemoved"}
        return Description(key[event.action], {"tag": tag}) if event.action in key else None

    register_child_timeline_source("company_tag", "company", "company_id", describe)

The frontend renders every such item ("child") as `t(message_key, {name, ...params})`, with
`name` the actor's name ("Anna lade till taggen Grossist"). List new message keys in
frontend/src/components/timeline/childEventKeys.ts.

Child items that are not rows with their own history (#138: the marketing suppressions of
a contact's addresses, which are keyed hashes and name no contact) are added with
`register_child_items(parent_entity_type, loader)`: the loader returns ready items of kind
"child" with the same payload.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from psycopg import sql

from crm.entities.registry import REGISTRY
from crm.timeline.sources import (
    Connection,
    SourceQuery,
    TimelineItem,
    register_timeline_source,
)

ACTIONS = ("created", "deleted", "restored")


@dataclass(frozen=True)
class ChildEvent:
    id: UUID
    action: str
    occurred_at: datetime
    # The child row as it is now (e.g. the tag link with its tag_id).
    child: dict[str, Any]
    # The "created" snapshot, if the action is "created".
    snapshot: dict[str, Any] | None = None
    # For an "updated" event of a tracked field (`fields=`): (field, old, new).
    change: tuple[str, Any, Any] | None = None


@dataclass(frozen=True)
class Description:
    message_key: str
    params: dict[str, Any] = field(default_factory=dict)


Describe = Callable[[Connection, ChildEvent], Awaitable[Description | None]]


@dataclass(frozen=True)
class ChildSource:
    child_entity_type: str
    parent_entity_type: str
    parent_column: str
    describe: Describe
    # Instead of parent_column: trusted SQL over the child row `c` giving the parent's id,
    # e.g. a sponsor obligation's company through its deal (#50).
    parent_sql: str | None = None
    # Field changes that also show on the parent (besides created/deleted/restored).
    fields: tuple[str, ...] = ()


_children: list[ChildSource] = []

ChildItemsLoader = Callable[[SourceQuery], Awaitable[list[TimelineItem]]]
_item_loaders: list[tuple[str, ChildItemsLoader]] = []


def register_child_timeline_source(
    child_entity_type: str,
    parent_entity_type: str,
    parent_column: str,
    describe: Describe,
    *,
    parent_sql: str | None = None,
    fields: tuple[str, ...] = (),
) -> Callable[[], None]:
    """Show the child's created/deleted/restored events (and changes of `fields`) on its
    parent; returns the function that removes it again (tests). `parent_sql` (trusted SQL
    over the child row `c`) replaces `parent_column` when the parent is reached through
    another table."""
    REGISTRY.get(child_entity_type)  # must be registered
    source = ChildSource(
        child_entity_type, parent_entity_type, parent_column, describe, parent_sql, tuple(fields)
    )
    _children.append(source)

    def unregister() -> None:
        if source in _children:
            _children.remove(source)

    return unregister


def register_child_items(parent_entity_type: str, loader: ChildItemsLoader) -> Callable[[], None]:
    """Add child items that do not come from `record_events` to the parent's timeline;
    returns the function that removes the loader again (tests). The loader honours
    `query.before` and `query.limit` like any timeline source."""
    entry = (parent_entity_type, loader)
    _item_loaders.append(entry)

    def unregister() -> None:
        if entry in _item_loaders:
            _item_loaders.remove(entry)

    return unregister


async def load_children(query: SourceQuery) -> list[TimelineItem]:
    items: list[TimelineItem] = []
    for parent, loader in list(_item_loaders):
        if parent == query.entity_type:
            items += await loader(query)
    for source in [s for s in _children if s.parent_entity_type == query.entity_type]:
        child = REGISTRY.get(source.child_entity_type)
        before = sql.SQL(" and (e.occurred_at, e.id) < (%s, %s)") if query.before else sql.SQL("")
        params: list[Any] = [
            query.organization_id,
            source.child_entity_type,
            query.organization_id,
            query.entity_id,
            list(ACTIONS),
            list(source.fields),
        ]
        if query.before:
            params += list(query.before)
        params.append(query.limit)
        parent = (
            sql.SQL(source.parent_sql)  # type: ignore[arg-type] - trusted, from code
            if source.parent_sql
            else sql.SQL("c.{}").format(sql.Identifier(source.parent_column))
        )
        cur = await query.conn.execute(
            sql.SQL(
                "select e.id, e.occurred_at, e.action, e.actor_type, e.actor_user_id, e.source,"
                " e.field, e.old_value, e.new_value, to_jsonb(c) as child"
                " from record_events e join {table} c on c.id = e.entity_id"
                " where e.organization_id = %s and e.entity_type = %s"
                " and c.organization_id = %s and {parent} = %s"
                " and (e.action = any(%s) or (e.action = 'updated' and e.field = any(%s)))"
            ).format(table=sql.Identifier(child.table), parent=parent)
            + before
            + sql.SQL(" order by e.occurred_at desc, e.id desc limit %s"),
            params,
        )
        for row in await cur.fetchall():
            event = ChildEvent(
                id=row["id"],
                action=row["action"],
                occurred_at=row["occurred_at"],
                child=row["child"],
                snapshot=row["new_value"] if row["action"] == "created" else None,
                change=(row["field"], row["old_value"], row["new_value"])
                if row["action"] == "updated"
                else None,
            )
            description = await source.describe(query.conn, event)
            if description is None:
                continue
            items.append(
                TimelineItem(
                    kind="child",
                    id=row["id"],
                    occurred_at=row["occurred_at"],
                    actor_type=row["actor_type"],
                    actor_user_id=row["actor_user_id"],
                    source=row["source"],
                    payload={
                        "child_entity_type": source.child_entity_type,
                        "child_id": str(event.child["id"]),
                        "action": event.action,
                        "message_key": description.message_key,
                        "params": description.params,
                    },
                )
            )
    return items


register_timeline_source("child", load_children)
