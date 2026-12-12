"""The public API's record shapes (#135), version 1.

One Pydantic model per resource: FastAPI builds the OpenAPI document from them, and the
write endpoints (#136) and webhook payloads (#137) reuse them. Each `*_out` function maps
a raw row and the domain service's presented shape (crm.kunder.*.present) to the model,
so the public contract is written out field by field here and does not follow every
change of the app's internal API.

Versioning: adding a field is allowed in v1; renaming or removing one needs /api/v2.

Left out on purpose: membership and role details of owners (only id and name), the
free-text privacy notes of contacts, anything about email messages or mailboxes (R1),
tokens, hashes and other secrets.
"""

from collections.abc import Mapping
from datetime import date, datetime
from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field


class PublicModel(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


# --- shared parts ----------------------------------------------------------------------


class UserRef(PublicModel):
    """A member of the organization (an owner, an assignee, an author)."""

    id: str
    name: str | None = None


class RecordRef(PublicModel):
    """Another record of the organization; `deleted` when it is in the Papperskorg."""

    id: str
    name: str | None = None
    deleted: bool = False


class Tag(PublicModel):
    id: str
    name: str
    color: str | None = None


class Link(PublicModel):
    """What a note or task is about."""

    entity_type: Literal["company", "person", "deal"]
    record_id: str
    name: str | None = None
    deleted: bool = False


class RecordBase(PublicModel):
    id: str
    created_at: datetime
    updated_at: datetime
    # Set only for records in the Papperskorg (listed with `include_deleted=true`).
    deleted_at: datetime | None = None


# --- resources -------------------------------------------------------------------------


class Company(RecordBase):
    name: str
    org_number: str | None = None
    domain: str | None = None
    website_url: str | None = None
    industry: str | None = None
    status: str | None = None
    lead_source: str | None = None
    lead_source_detail: str | None = None
    phone: str | None = None
    address_line1: str | None = None
    address_line2: str | None = None
    postal_code: str | None = None
    city: str | None = None
    country: str | None = None
    linkedin_url: str | None = None
    description: str | None = None
    owner: UserRef | None = None
    tags: list[Tag] = Field(default_factory=list)
    custom_fields: dict[str, Any] = Field(default_factory=dict)


class PersonEmail(PublicModel):
    email: str
    is_primary: bool
    label: str | None = None


class Person(RecordBase):
    display_name: str
    first_name: str | None = None
    last_name: str | None = None
    job_title: str | None = None
    company: RecordRef | None = None
    emails: list[PersonEmail] = Field(default_factory=list)
    phone: str | None = None
    mobile_phone: str | None = None
    linkedin_url: str | None = None
    outreach_status: str | None = None
    outreach_status_changed_at: datetime | None = None
    preferred_language: str | None = None
    last_contacted_at: datetime | None = None
    last_reply_at: datetime | None = None
    next_follow_up_date: date | None = None
    description: str | None = None
    legal_basis: str | None = None
    data_source: str | None = None
    data_source_detail: str | None = None
    collected_at: datetime | None = None
    privacy_info_provided_at: datetime | None = None
    do_not_contact: bool = False
    objected_at: datetime | None = None
    owner: UserRef | None = None
    tags: list[Tag] = Field(default_factory=list)
    custom_fields: dict[str, Any] = Field(default_factory=dict)


class Pipeline(PublicModel):
    id: str
    name: str | None = None
    kind: str | None = None


class Stage(PublicModel):
    id: str
    name: str | None = None
    key: str | None = None
    category: str | None = None
    probability: int | None = None


class SponsorshipPackage(PublicModel):
    id: str
    name: str | None = None


class Deal(RecordBase):
    name: str
    pipeline: Pipeline
    stage: Stage
    season: str | None = None
    sponsorship_package: SponsorshipPackage | None = None
    amount_minor: int | None = Field(
        default=None, description="Amount in minor units (öre for SEK)."
    )
    currency: str | None = None
    amount_interval: str | None = None
    expected_close_date: date | None = None
    probability: int | None = None
    effective_probability: int | None = None
    company: RecordRef | None = None
    primary_contact: RecordRef | None = None
    stage_changed_at: datetime | None = None
    closed_at: datetime | None = None
    lost_reason: str | None = None
    description: str | None = None
    next_follow_up_date: date | None = None
    owner: UserRef | None = None
    custom_fields: dict[str, Any] = Field(default_factory=dict)


class Note(RecordBase):
    title: str | None = None
    text: str | None = Field(default=None, description="The note as plain text.")
    body: dict[str, Any] | None = Field(
        default=None, description="The note as a ProseMirror document."
    )
    author: UserRef | None = None
    links: list[Link] = Field(default_factory=list)


class Task(RecordBase):
    title: str
    description: str | None = None
    due_date: date | None = None
    status: str
    assignee: UserRef | None = None
    completed_at: datetime | None = None
    links: list[Link] = Field(default_factory=list)


class QuoteTier(PublicModel):
    id: str
    name: str | None = None


class QuoteRef(PublicModel):
    """Another quote: the one this replaces, or the newest one that replaces it."""

    id: str
    quote_number: str | None = None
    deleted: bool = False


class Quote(RecordBase):
    quote_number: str
    title: str
    status: Literal["draft", "sent", "accepted", "rejected", "expired", "withdrawn"] = Field(
        description="Changed only by the status actions: PATCH `status` (see the guide)."
    )
    deal: RecordRef
    company: RecordRef
    contact_person: RecordRef | None = None
    supersedes: QuoteRef | None = None
    superseded_by: QuoteRef | None = None
    tier: QuoteTier | None = None
    sponsorship_package: SponsorshipPackage | None = None
    amount_minor: int | None = Field(
        default=None, description="Amount in minor units (öre for SEK)."
    )
    currency: str | None = None
    billing_period: str | None = None
    value_description: str | None = None
    invoice_volume_per_month: int | None = None
    binding_months: int | None = None
    valid_until: date | None = None
    sent_at: datetime | None = None
    decided_at: datetime | None = None
    decision_reason: str | None = None
    owner: UserRef | None = None
    notes: str | None = None


class HistoryActor(PublicModel):
    type: Literal["user", "system", "import", "integration", "support"]
    user: UserRef | None = None
    name: str | None = Field(
        default=None, description='An integration: "API: <the key\'s name>" (#136).'
    )


class HistoryEntry(PublicModel):
    """One field-level change (or a created/deleted/restored/erased event)."""

    id: str
    occurred_at: datetime
    action: Literal["created", "updated", "deleted", "restored", "erased"]
    field: str | None = None
    old_value: Any = None
    new_value: Any = None
    actor: HistoryActor
    source: str


# --- list and single responses ----------------------------------------------------------


T = TypeVar("T")


class Page(PublicModel, Generic[T]):
    data: list[T]
    next_cursor: str | None = Field(
        default=None, description="Pass as `cursor` for the next page; null on the last page."
    )


class One(PublicModel, Generic[T]):
    data: T


class ErrorDetail(BaseModel):
    model_config = ConfigDict(extra="allow")

    code: str
    request_id: str | None = None


class ErrorBody(BaseModel):
    error: ErrorDetail


# --- mapping ----------------------------------------------------------------------------


def _user(value: Mapping[str, Any] | None) -> dict[str, Any] | None:
    return {"id": value["id"], "name": value.get("name")} if value else None


def _base(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "deleted_at": row.get("deleted_at"),
    }


def company_out(row: Mapping[str, Any], presented: Mapping[str, Any]) -> Company:
    return Company.model_validate(
        {**presented, **_base(row), "owner": _user(presented.get("owner"))}
    )


def person_out(row: Mapping[str, Any], presented: Mapping[str, Any]) -> Person:
    return Person.model_validate(
        {**presented, **_base(row), "owner": _user(presented.get("owner"))}
    )


def deal_out(row: Mapping[str, Any], presented: Mapping[str, Any]) -> Deal:
    return Deal.model_validate(
        {
            **presented,
            **_base(row),
            "pipeline": {
                "id": presented["pipeline_id"],
                "name": presented.get("pipeline_name"),
                "kind": presented.get("pipeline_kind"),
            },
            "owner": _user(presented.get("owner")),
        }
    )


def note_out(row: Mapping[str, Any], presented: Mapping[str, Any]) -> Note:
    author = presented.get("author_id")
    return Note.model_validate(
        {
            **presented,
            **_base(row),
            "text": row.get("body_text"),
            "author": {"id": author, "name": presented.get("author")} if author else None,
        }
    )


def task_out(row: Mapping[str, Any], presented: Mapping[str, Any]) -> Task:
    return Task.model_validate(
        {**presented, **_base(row), "assignee": _user(presented.get("assignee"))}
    )


def quote_out(row: Mapping[str, Any], presented: Mapping[str, Any]) -> Quote:
    return Quote.model_validate({**presented, **_base(row), "owner": _user(presented.get("owner"))})


def _integration_name(row: Mapping[str, Any]) -> str | None:
    detail = row.get("source_detail") or {}
    if row["actor_type"] != "integration" or not detail.get("api_key_name"):
        return None
    return f"API: {detail['api_key_name']}"


def history_out(row: Mapping[str, Any], names: Mapping[Any, str]) -> HistoryEntry:
    user_id = row["actor_user_id"]
    return HistoryEntry(
        id=str(row["id"]),
        occurred_at=row["occurred_at"],
        action=row["action"],
        field=row["field"],
        old_value=row["old_value"],
        new_value=row["new_value"],
        actor=HistoryActor(
            type=row["actor_type"],
            user=UserRef(id=str(user_id), name=names.get(user_id)) if user_id else None,
            name=_integration_name(row),
        ),
        source=row["source"],
    )
