"""Everything that references a company or a contact, for merges (#62).

Each `Relation` names a column pointing at a company or a person: a foreign key, or a
polymorphic `target_type` + `target_id` pair. A merge re-points it from the merged record
to the survivor (`on_merge`) and an undo points it back (`on_unmerge`); both default to
that. Rows that would collide with one the survivor already has (junction tables: the same
tag, note or task twice) are soft-deleted instead and restored by an undo.

tests/integration/merge/test_registry_introspection.py reads the schema and fails when a
foreign key to `companies` or `people`, or a `*target_type`/`*target_id` pair, is missing
here, so a later epic cannot add a relation a merge would orphan. Columns that must keep
pointing at the merged record (an import's history) are listed in KEPT with the reason.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from crm.tenant.context import OrgContext
from crm.tenant.tx import Connection

Hook = Callable[[Connection, OrgContext, "Relation", UUID, UUID], Awaitable[list[dict[str, Any]]]]


@dataclass(frozen=True)
class Relation:
    table: str
    column: str
    # The entity type it points at: "company" or "person".
    target: str
    # Polymorphic references: the type column and the value meaning `target`.
    type_column: str | None = None
    type_value: str | None = None
    # Columns that, with `column`, are unique among live rows (a junction table): a row
    # that would duplicate one of the survivor's is soft-deleted rather than re-pointed.
    unique_with: tuple[str, ...] = ()
    # Trusted SQL: which rows count as live in the preview. Append-only tables without
    # `deleted_at` say what stands in for it (outreach events: `voided_at is null`).
    live_condition: str = "deleted_at is null"
    # Custom behaviour (e.g. the follow-up epic's `reassign_contact`); None: re-point.
    on_merge: Hook | None = None
    on_unmerge: Hook | None = None


_relations: list[Relation] = []


class RegistryError(ValueError):
    pass


def register_relation(relation: Relation) -> Relation:
    if (relation.on_merge is None) != (relation.on_unmerge is None):
        raise RegistryError(f"{relation.table}.{relation.column}: on_merge needs on_unmerge")
    if any(r.table == relation.table and r.column == relation.column and
           r.type_value == relation.type_value for r in _relations):  # fmt: skip
        raise RegistryError(f"{relation.table}.{relation.column} is already registered")
    _relations.append(relation)
    return relation


def relations_for(entity_type: str) -> list[Relation]:
    return [r for r in _relations if r.target == entity_type]


def all_relations() -> list[Relation]:
    return list(_relations)


# Columns that reference companies or contacts but must not move, with the reason.
KEPT: dict[tuple[str, str], str] = {
    ("people", "merged_into_id"): "the merge marker itself",
    ("companies", "merged_into_id"): "the merge marker itself",
    (
        "audit_log",
        "target_type",
    ): "the audit log records what happened to each record; never rewritten",
    ("import_rows", "result_record_id"): "an import's history names the record it wrote then",
    ("esp_contact_links", "person_id"): (
        "the merged contact's address leaves the ESP lists at the next sync (#141); the "
        "survivor has its own link"
    ),
    ("newsletter_signups", "person_id"): (
        "the signup log (#143) names the contact the signup created or found then; the "
        "consent itself moves with the merge"
    ),
    (
        "attachments",
        "target_type",
    ): "files belong to quotes (#122), never to a company or contact, so a merge has none to move",
    ("import_rows", "match_record_id"): "an import's history names the record it matched then",
    (
        "outreach_batch_items",
        "person_id",
    ): "a batch's report names the contact it prepared the email for; the draft moves (#144)",
}

for _relation in (
    # Companies
    Relation("people", "company_id", "company"),
    Relation("deals", "company_id", "company"),
    # Offerter (#119): the same customer after a merge.
    Relation("quotes", "company_id", "company"),
    Relation("company_tags", "company_id", "company", unique_with=("tag_id",)),
    Relation("note_links", "company_id", "company", unique_with=("note_id",)),
    Relation("task_links", "company_id", "company", unique_with=("task_id",)),
    Relation("email_participants", "company_id", "company"),
    Relation("email_drafts", "company_id", "company"),
    # "Senaste inskick" (#123) links what a website form created; it follows the survivor.
    Relation("inbound_submissions", "created_company_id", "company", live_condition="true"),
    Relation(
        "favorites", "target_id", "company", type_column="target_type", type_value="company",
        unique_with=("user_id", "target_type"),
    ),
    # Contacts
    Relation("deals", "primary_contact_id", "person"),
    Relation("quotes", "contact_person_id", "person"),
    Relation("person_tags", "person_id", "person", unique_with=("tag_id",)),
    Relation("note_links", "person_id", "person", unique_with=("note_id",)),
    Relation("task_links", "person_id", "person", unique_with=("task_id",)),
    Relation("email_participants", "contact_id", "person"),
    # Möten (#127): the survivor took part in the merged contact's meetings.
    Relation("calendar_event_participants", "person_id", "person"),
    Relation("email_drafts", "contact_id", "person"),
    Relation("inbound_submissions", "created_person_id", "person", live_condition="true"),
    Relation("person_emails", "person_id", "person"),
    Relation(
        "favorites", "target_id", "person", type_column="target_type", type_value="person",
        unique_with=("user_id", "target_type"),
    ),
):  # fmt: skip
    register_relation(_relation)
