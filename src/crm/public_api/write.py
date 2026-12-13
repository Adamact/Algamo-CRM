"""The write endpoints of the public API (#136), four per resource:

    POST   /api/v1/{resource}                         create            201, `Idempotency-Key`
    PATCH  /api/v1/{resource}/{record_id}             change fields     200, `If-Match`
    DELETE /api/v1/{resource}/{record_id}             to the Papperskorg 204 (soft delete)
    POST   /api/v1/{resource}/{record_id}/restore     from the Papperskorg 200, `Idempotency-Key`

for companies, people, deals, notes, tasks and quotes. They need a "Läsa och skriva" key
(`write` scope; 403 `insufficient_scope` otherwise) and run the app's own domain services
(crm.kunder.*) with the same validation as a form in the app, in `integration_tx`: row-
level security, history and the audit log apply exactly as for a member's save.

- **Actor.** Nothing is done as a person: the services get an `ApiWriteContext` whose
  user has no id. Field history says `actor_type = integration`, `source = api` and, in
  `source_ref` / `source_detail`, the key's id, name and prefix: the timeline shows
  "API: {nyckelnamn}". The request's `http.request` audit row is written in the same
  transaction with the key (id, prefix, name, creator) and the record as its target.
- **Concurrency.** Responses carry the record's version as `ETag`. A PATCH (or DELETE)
  with `If-Match` gets 412 `precondition_failed` when the record changed since; without
  it, the write goes ahead and history shows both writes. The record is locked while it
  is changed.
- **Idempotency.** A POST may carry `Idempotency-Key` (crm.public_api.idempotency).
- **References.** Ids in a body (a `company_id`, an owner, a link) are checked by the
  services against the key's organization: another organization's id gets 422, exactly
  like an unknown one, and is never linked.
- **Quotes.** A quote's status changes only through the app's status actions
  (crm.kunder.quote_workflow): `status` in a body is the status to move to, so
  `"sent"` on create or PATCH is the app's "Skicka" with its deal stage sync
  (`sync_deal_stage_from_quote`), and `"rejected"` needs a `decision_reason`. The same
  status as now changes nothing; any other move is 409 `illegal_transition`. Nothing is
  sent to anyone (R1): "sent" records that the quote went out.
- **Never.** No hard delete, no email or mailbox endpoints (R1), and nothing about
  members, roles, settings, mail connections, tokens or other secrets. A body cannot set
  `organization_id` (unknown fields are refused with 422).
"""

import functools
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse
from psycopg import errors, sql
from pydantic import BaseModel, ConfigDict, Field

from crm.api.companies import CompanyValues
from crm.api.deals import DealValues
from crm.api.people import EmailIn, PersonValues
from crm.api.quotes import QuoteValues
from crm.audit.service import current_request, record_integration_request_in_tx
from crm.auth.deps import CurrentUser
from crm.auth.permissions import Permission
from crm.core.db import Database
from crm.core.errors import ApiError
from crm.history.context import set_history_context
from crm.kunder import companies, deals, notes, people, quote_workflow, quotes, tasks
from crm.public_api import idempotency, serializers
from crm.public_api.auth import ApiKeyContext, require_write_key
from crm.public_api.etags import etag, matches
from crm.public_api.read import ERRORS, NOT_FOUND, _camel
from crm.public_api.resources import RESOURCES, Resource, get_record
from crm.tenant.context import Organization
from crm.tenant.tx import Connection, integration_tx

# --- the actor -----------------------------------------------------------------------

# What a "Läsa och skriva" key may do with records: everything a member's form may, and
# restoring anything in the Papperskorg (keys are made by owners and admins).
WRITE_PERMISSIONS: frozenset[Permission] = frozenset(
    {"records.read", "records.write", "records.delete", "records.restore_any"}
)


@dataclass(frozen=True)
class ApiWriteContext:
    """The context the domain services get for a public API write.

    Shaped like `crm.tenant.context.OrgContext`: `user` is a stand-in without an id, so
    `created_by_user_id`, `updated_by_user_id`, `deleted_by_user_id` and history's
    `actor_user_id` stay null (the key is no person), and nothing defaults to "the
    caller" as owner or assignee. `actor_type` makes `log_audit` write `integration`.
    """

    org: Organization
    user: CurrentUser
    request_id: str | None
    db: Database
    key_id: UUID
    permissions: frozenset[Permission] = WRITE_PERMISSIONS
    membership: None = None
    actor_type: str = "integration"


def write_context(ctx: ApiKeyContext) -> ApiWriteContext:
    name = ctx.key.name if ctx.key else ""
    return ApiWriteContext(
        org=ctx.org,
        user=CurrentUser(
            id=None,  # type: ignore[arg-type]
            email="",
            display_name=f"API: {name}",
            locale=ctx.org.default_locale,
            session_id=UUID(int=0),
        ),
        request_id=ctx.request_id,
        db=ctx.db,
        key_id=ctx.key_id,
    )


# --- request bodies --------------------------------------------------------------------
# The app's own field models, with unknown fields refused: a misspelt field (or an
# `organization_id`) is a 422, not silently ignored.


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CompanyUpdate(CompanyValues):
    model_config = ConfigDict(extra="forbid", title="CompanyUpdate")

    confirm_personal_number: bool = Field(
        default=False,
        description="Confirm that an org.nr that is a personnummer (a sole trader) is meant.",
    )


class CompanyCreate(CompanyUpdate):
    model_config = ConfigDict(extra="forbid", title="CompanyCreate")

    acknowledged_duplicate_ids: list[UUID] = Field(
        default_factory=list,
        max_length=20,
        description="Create despite these likely duplicates (from a 409 `duplicate_candidates`).",
    )


class PersonUpdate(PersonValues):
    model_config = ConfigDict(extra="forbid", title="PersonUpdate")


class PersonEmailIn(EmailIn):
    model_config = ConfigDict(extra="forbid", title="PersonEmailIn")


class PersonCreate(PersonUpdate):
    model_config = ConfigDict(extra="forbid", title="PersonCreate")

    emails: list[PersonEmailIn] = Field(default_factory=list, max_length=20)
    acknowledged_duplicate_ids: list[UUID] = Field(
        default_factory=list,
        max_length=20,
        description="Create despite these likely duplicates (from a 409 `duplicate_candidates`).",
    )


class DealCreate(DealValues):
    model_config = ConfigDict(extra="forbid", title="DealCreate")


class DealUpdate(DealValues):
    model_config = ConfigDict(extra="forbid", title="DealUpdate")


class LinkIn(_Strict):
    entity_type: Literal["company", "person", "deal"]
    record_id: UUID


class NoteUpdate(_Strict):
    title: str | None = Field(default=None, max_length=300)
    text: str | None = Field(
        default=None, max_length=100_000, description="Plain text; lines become paragraphs."
    )
    body: dict[str, Any] | None = Field(
        default=None, description="A ProseMirror document, instead of `text`."
    )


class NoteCreate(NoteUpdate):
    links: list[LinkIn] = Field(min_length=1, max_length=20)


class TaskUpdate(_Strict):
    title: str | None = Field(default=None, max_length=300)
    description: str | None = Field(default=None, max_length=10_000)
    due_date: date | None = None
    status: Literal["todo", "in_progress", "done"] | None = None
    assignee_user_id: UUID | None = None


class TaskCreate(TaskUpdate):
    title: str = Field(max_length=300)  # type: ignore[assignment]
    links: list[LinkIn] = Field(min_length=1, max_length=20)


QuoteStatus = Literal["sent", "accepted", "rejected", "withdrawn"]


class QuoteUpdate(QuoteValues):
    """The app's quote fields (`QuoteValues` and the fields its service accepts), and the
    status to move to."""

    model_config = ConfigDict(extra="forbid", title="QuoteUpdate")

    contact_person_id: UUID | None = None
    tier_id: UUID | None = None
    sponsorship_package_id: UUID | None = None
    amount_minor: int | None = Field(
        default=None, ge=0, description="Amount in minor units (öre for SEK), or `amount`."
    )
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    billing_period: Literal["one_time", "monthly", "yearly"] | None = None
    invoice_volume_per_month: int | None = Field(default=None, ge=0)
    binding_months: int | None = Field(default=None, ge=0)
    valid_until: date | None = None
    owner_user_id: UUID | None = None
    status: QuoteStatus | None = Field(
        default=None,
        description="Move the quote to this status with the app's action: `sent` (Skicka,"
        " moves the deal to Offert skickad), `accepted`, `rejected` (with"
        " `decision_reason`) or `withdrawn`.",
    )
    decision_reason: str | None = Field(
        default=None, max_length=10_000, description="Why it was rejected (`rejected` only)."
    )


class QuoteCreate(QuoteUpdate):
    model_config = ConfigDict(extra="forbid", title="QuoteCreate")

    deal_id: UUID
    status: Literal["draft", "sent"] = Field(  # type: ignore[assignment]
        default="draft", description="`sent`: created and marked sent (Skicka) at once."
    )


# --- per resource: the domain services -------------------------------------------------

Values = dict[str, Any]


def _values(body: BaseModel, *exclude: str) -> Values:
    return body.model_dump(exclude_unset=True, exclude=set(exclude))


def _note_body(values: Values) -> Values:
    """`text` (plain) or `body` (ProseMirror), never both."""
    if "text" in values and "body" in values:
        raise ApiError(422, "invalid_field", details={"field": "text", "reason": "text_or_body"})
    if "text" in values:
        text = values.pop("text") or ""
        values["body"] = {
            "type": "doc",
            "content": [
                {"type": "paragraph", "content": [{"type": "text", "text": line}]}
                if line
                else {"type": "paragraph"}
                for line in text.split("\n")
            ],
        }
    return values


_LINK_TABLES = {"company": "companies", "person": "people", "deal": "deals"}


async def _links(
    conn: Connection, ctx: ApiWriteContext, body: NoteCreate | TaskCreate
) -> list[tuple[str, UUID]]:
    """The links of a new note or task. A record that is not this organization's (or is
    in the Papperskorg) is an invalid field, 422, like any other id in a body: the app's
    services answer 404 there, which would read as "no such note"."""
    links = [(link.entity_type, link.record_id) for link in body.links]
    for index, (entity, record_id) in enumerate(links):
        cur = await conn.execute(
            sql.SQL(
                "select 1 from {} where organization_id = %s and id = %s and deleted_at is null"
            ).format(sql.Identifier(_LINK_TABLES[entity])),
            (ctx.org.id, record_id),
        )
        if await cur.fetchone() is None:
            raise ApiError(
                422,
                "invalid_field",
                details={"field": f"links.{index}.record_id", "reason": "not_found"},
            )
    return links


async def _create_company(conn: Connection, ctx: ApiWriteContext, body: Any) -> UUID:
    row = await companies.create_company(
        conn,
        ctx,  # type: ignore[arg-type]
        _values(body, "confirm_personal_number", "acknowledged_duplicate_ids"),
        confirm_personal_number=body.confirm_personal_number,
        acknowledged_duplicate_ids=body.acknowledged_duplicate_ids,
    )
    return UUID(str(row["id"]))


async def _update_company(
    conn: Connection, ctx: ApiWriteContext, record_id: UUID, body: Any, version: datetime
) -> None:
    await companies.update_company_form(
        conn,
        ctx,  # type: ignore[arg-type]
        record_id,
        _values(body, "confirm_personal_number"),
        version,
        confirm_personal_number=body.confirm_personal_number,
    )


async def _create_person(conn: Connection, ctx: ApiWriteContext, body: Any) -> UUID:
    row = await people.create_person(
        conn,
        ctx,  # type: ignore[arg-type]
        _values(body, "emails", "acknowledged_duplicate_ids"),
        [email.model_dump() for email in body.emails],
        acknowledged_duplicate_ids=body.acknowledged_duplicate_ids,
    )
    return UUID(str(row["id"]))


async def _update_person(
    conn: Connection, ctx: ApiWriteContext, record_id: UUID, body: Any, version: datetime
) -> None:
    await people.update_person_form(conn, ctx, record_id, _values(body), version)  # type: ignore[arg-type]


async def _create_deal(conn: Connection, ctx: ApiWriteContext, body: Any) -> UUID:
    values = _values(body)
    values.setdefault("owner_user_id", None)  # no caller to default to
    row = await deals.create_deal(conn, ctx, values)  # type: ignore[arg-type]
    return UUID(str(row["id"]))


async def _update_deal(
    conn: Connection, ctx: ApiWriteContext, record_id: UUID, body: Any, version: datetime
) -> None:
    await deals.update_deal_form(conn, ctx, record_id, _values(body), version)  # type: ignore[arg-type]


async def _create_note(conn: Connection, ctx: ApiWriteContext, body: Any) -> UUID:
    values = _note_body(_values(body, "links"))
    if "body" not in values:
        raise ApiError(422, "invalid_field", details={"field": "text", "reason": "required"})
    row = await notes.create_note(
        conn,
        ctx,  # type: ignore[arg-type]
        title=values.get("title"),
        body=values["body"],
        links=await _links(conn, ctx, body),
    )
    return UUID(str(row["id"]))


async def _update_note(
    conn: Connection, ctx: ApiWriteContext, record_id: UUID, body: Any, version: datetime
) -> None:
    await notes.update_note(
        conn,
        ctx,  # type: ignore[arg-type]
        record_id,
        values=_note_body(_values(body)),
        expected_updated_at=version,
    )


async def _create_task(conn: Connection, ctx: ApiWriteContext, body: Any) -> UUID:
    values = _values(body, "links")
    values.setdefault("assignee_user_id", None)  # no caller to default to
    links = await _links(conn, ctx, body)
    row = await tasks.create_task(conn, ctx, values, links)  # type: ignore[arg-type]
    return UUID(str(row["id"]))


async def _update_task(
    conn: Connection, ctx: ApiWriteContext, record_id: UUID, body: Any, version: datetime
) -> None:
    del version  # the row is locked: the expected values are its current ones
    current = await tasks.live_task(conn, ctx, record_id)  # type: ignore[arg-type]
    changes = [(name, current[name], value) for name, value in _values(body).items()]
    if changes:
        await tasks.update_task(conn, ctx, record_id, changes)  # type: ignore[arg-type]


_QUOTE_ACTIONS: dict[str, str] = {
    "sent": "send",
    "accepted": "accept",
    "rejected": "reject",
    "withdrawn": "withdraw",
}


def _quote_values(body: Any) -> Values:
    if body.decision_reason is not None and body.status != "rejected":
        raise quotes.invalid("decision_reason", "only_when_rejected")
    return _values(body, "status", "decision_reason")


async def _quote_status(
    conn: Connection,
    ctx: ApiWriteContext,
    row: Mapping[str, Any],
    status: str | None,
    *,
    valid_until: date | None = None,
    reason: str | None = None,
) -> None:
    """Move the quote to `status` with the app's status action: validation, the deal
    stage sync on `sent`, the expiry reminder and the `quote.status_changed` audit row."""
    if status is None or status == row["status"]:
        return  # already there (a retry): nothing to do
    action = _QUOTE_ACTIONS.get(status)
    if action is None:
        raise ApiError(409, "illegal_transition", details={"status": row["status"]})
    await quote_workflow.change_status(
        conn,
        ctx,  # type: ignore[arg-type]
        row["id"],
        quote_workflow.StatusChange(
            action=action,
            expected_updated_at=row["updated_at"],
            valid_until=valid_until,
            reason=reason,
        ),
    )


async def _create_quote(conn: Connection, ctx: ApiWriteContext, body: Any) -> UUID:
    values = _quote_values(body)
    row = await quotes.create_quote(conn, ctx, values)  # type: ignore[arg-type]
    await _quote_status(conn, ctx, row, body.status)
    return UUID(str(row["id"]))


async def _update_quote(
    conn: Connection, ctx: ApiWriteContext, record_id: UUID, body: Any, version: datetime
) -> None:
    values = _quote_values(body)
    current = await quotes.live_quote(conn, ctx, record_id)  # type: ignore[arg-type]
    sending = body.status == "sent" and current["status"] != "sent"
    # Sending takes its "Giltig till" with it: an expired quote is re-sent only with a
    # new date, which the send action checks.
    valid_until = values.pop("valid_until", None) if sending else None
    row = current
    if values:
        row = await quotes.update_quote(conn, ctx, record_id, values, version)  # type: ignore[arg-type]
    await _quote_status(
        conn, ctx, row, body.status, valid_until=valid_until, reason=body.decision_reason
    )


Create = Callable[[Connection, ApiWriteContext, Any], Awaitable[UUID]]
Update = Callable[[Connection, ApiWriteContext, UUID, Any, datetime], Awaitable[None]]
Remove = Callable[[Connection, Any, UUID], Awaitable[None]]


@dataclass(frozen=True)
class Writer:
    resource: Resource
    create_model: type[BaseModel]
    update_model: type[BaseModel]
    create: Create
    update: Update
    delete: Remove
    restore: Remove
    # Unique indexes a concurrent save can hit, and the code the client gets.
    unique: Mapping[str, str] = field(default_factory=dict)


_BY_NAME = {resource.name: resource for resource in RESOURCES}

WRITERS: tuple[Writer, ...] = (
    Writer(
        _BY_NAME["companies"],
        CompanyCreate,
        CompanyUpdate,
        _create_company,
        _update_company,
        companies.delete_company,
        companies.restore_company,
        {"companies_organization_org_number_key": "org_number_taken"},
    ),
    Writer(
        _BY_NAME["people"],
        PersonCreate,
        PersonUpdate,
        _create_person,
        _update_person,
        people.delete_person,
        people.restore_person,
        {"person_emails_organization_email_key": "email_taken"},
    ),
    Writer(
        _BY_NAME["deals"],
        DealCreate,
        DealUpdate,
        _create_deal,
        _update_deal,
        deals.delete_deal,
        deals.restore_deal,
    ),
    Writer(
        _BY_NAME["notes"],
        NoteCreate,
        NoteUpdate,
        _create_note,
        _update_note,
        notes.delete_note,
        notes.restore_note,
    ),
    Writer(
        _BY_NAME["tasks"],
        TaskCreate,
        TaskUpdate,
        _create_task,
        _update_task,
        tasks.delete_task,
        tasks.restore_task,
    ),
    Writer(
        _BY_NAME["quotes"],
        QuoteCreate,
        QuoteUpdate,
        _create_quote,
        _update_quote,
        quotes.delete_quote,
        quotes.restore_quote,
    ),
)


# --- the write transaction -------------------------------------------------------------


@dataclass
class Answer:
    status: int
    body: dict[str, Any] | None
    version: datetime | None = None
    replayed: bool = False

    def response(self, location: str | None = None) -> Response:
        headers: dict[str, str] = {}
        if self.version is not None:
            headers["ETag"] = etag(self.version)
        if location is not None:
            headers["Location"] = location
        if self.replayed:
            headers[idempotency.REPLAYED_HEADER] = "true"
        if self.body is None:
            return Response(status_code=self.status, headers=headers)
        return JSONResponse(self.body, status_code=self.status, headers=headers)


@asynccontextmanager
async def write_tx(ctx: ApiKeyContext) -> AsyncIterator[Connection]:
    """One write: the key's organization, history attributed to the key, and the
    request's audit row marked written once the transaction commits."""
    async with integration_tx(ctx.db, ctx.org.id, ctx.request_id) as conn:
        await set_history_context(
            conn,
            source="api",
            source_ref=str(ctx.key_id),
            detail={
                "api_key_name": ctx.key.name if ctx.key else None,
                "api_key_prefix": ctx.key.prefix if ctx.key else None,
            },
        )
        yield conn
    request = current_request.get()
    if request is not None and request.extra.get("audit_written_in_tx"):
        request.written = True


async def _audit(
    conn: Connection, ctx: ApiKeyContext, status: int, target: tuple[str, UUID] | None
) -> None:
    if await record_integration_request_in_tx(
        conn, ctx.org.id, ctx.request_id, status=status, target=target
    ):
        request = current_request.get()
        if request is not None:
            request.extra["audit_written_in_tx"] = True


async def _locked(
    conn: Connection, ctx: ApiKeyContext, resource: Resource, record_id: UUID, *, deleted: bool
) -> dict[str, Any]:
    """Lock the record (live, or in the Papperskorg); 404 when there is none here."""
    query = sql.SQL(
        "select * from {} where organization_id = %s and id = %s and deleted_at is {} for update"
    ).format(sql.Identifier(resource.table), sql.SQL("not null" if deleted else "null"))
    cur = await conn.execute(query, (ctx.org.id, record_id))
    row = await cur.fetchone()
    if row is None:
        raise ApiError(404, "not_found")
    return dict(row)


def _check_version(row: Mapping[str, Any], if_match: str | None) -> None:
    if if_match is not None and not matches(if_match, etag(row["updated_at"])):
        raise ApiError(412, "precondition_failed", headers={"ETag": etag(row["updated_at"])})


async def _present(
    conn: Connection, ctx: ApiKeyContext, resource: Resource, record_id: UUID
) -> tuple[dict[str, Any], datetime]:
    record = await get_record(conn, ctx, resource, record_id, include_deleted=True)
    return {"data": record.model_dump(mode="json")}, record.updated_at  # type: ignore[attr-defined]


def _unique_conflict(writer: Writer, error: errors.UniqueViolation) -> ApiError:
    """Two saves of one org.nr (or address) at the same moment: the index decides."""
    return ApiError(409, writer.unique.get(error.diag.constraint_name or "", "conflict"))


def _replay(replay: idempotency.Replay) -> Answer:
    data = (replay.body or {}).get("data") or {}
    version = datetime.fromisoformat(data["updated_at"]) if data.get("updated_at") else None
    return Answer(replay.status, replay.body, version, replayed=True)


async def _idempotent_post(
    request: Request,
    ctx: ApiKeyContext,
    key: str | None,
    body: BaseModel | None,
    work: Callable[[Connection], Awaitable[Answer]],
    writer: Writer,
) -> Answer:
    if key is not None:
        idempotency.check_key(key)
    hashed = idempotency.request_hash(
        "POST", request.url.path, body.model_dump(mode="json", exclude_unset=True) if body else {}
    )
    try:
        async with write_tx(ctx) as conn:
            if key is not None:
                replay = await idempotency.claim(conn, ctx.org.id, ctx.key_id, key, hashed)
                if replay is not None:
                    return _replay(replay)
            answer = await work(conn)
            if key is not None:
                await idempotency.store(
                    conn, ctx.org.id, ctx.key_id, key, answer.status, answer.body
                )
    except errors.UniqueViolation as error:
        raise _unique_conflict(writer, error) from None
    return answer


# --- the routes ------------------------------------------------------------------------

WRITE_ERRORS: dict[int | str, dict[str, Any]] = {
    **ERRORS,
    403: {
        "model": serializers.ErrorBody,
        "description": "The key may only read (`insufficient_scope`)",
    },
    409: {
        "model": serializers.ErrorBody,
        "description": "A conflict: a duplicate (`duplicate_candidates`, `org_number_taken`, "
        "`email_taken`), or the organization is being offboarded (`org_offboarding`)",
    },
    422: {
        "model": serializers.ErrorBody,
        "description": "Invalid field (`validation_error`, `invalid_field`), an id that is "
        "not this organization's, or an `Idempotency-Key` reused with another request",
    },
}
PRECONDITION: dict[int | str, dict[str, Any]] = {
    412: {
        "model": serializers.ErrorBody,
        "description": "`If-Match` names an older version (`precondition_failed`)",
    },
}

Ctx = Annotated[ApiKeyContext, Depends(require_write_key)]
IdempotencyKey = Annotated[
    str | None,
    Header(
        alias=idempotency.HEADER,
        # No max_length: a longer key would be FastAPI's generic `validation_error`;
        # idempotency.check_key answers the documented `invalid_idempotency_key`.
        description="Your own key for this request (e.g. a UUID), 1 to 255 visible ASCII "
        "characters: a repeat within 24 hours returns the first response and changes nothing.",
    ),
]
IfMatch = Annotated[
    str | None,
    Header(
        alias="If-Match",
        max_length=500,
        description="The `ETag` you read: 412 if the record has changed since.",
    ),
]


def _add_writer(router: APIRouter, writer: Writer) -> None:
    resource = writer.resource
    entity = resource.entity_type
    title = _camel(resource.singular)
    create_model = writer.create_model
    update_model = writer.update_model

    async def create_record(
        request: Request,
        ctx: Ctx,
        body: create_model,  # type: ignore[valid-type]
        idempotency_key: IdempotencyKey = None,
    ) -> Response:
        async def work(conn: Connection) -> Answer:
            record_id = await writer.create(conn, write_context(ctx), body)
            payload, version = await _present(conn, ctx, resource, record_id)
            await _audit(conn, ctx, 201, (entity, record_id))
            return Answer(201, payload, version)

        answer = await _idempotent_post(request, ctx, idempotency_key, body, work, writer)
        location = None
        if answer.body and answer.body.get("data", {}).get("id"):
            location = f"{request.url.path}/{answer.body['data']['id']}"
        return answer.response(location)

    async def update_record(
        ctx: Ctx,
        record_id: UUID,
        body: update_model,  # type: ignore[valid-type]
        if_match: IfMatch = None,
    ) -> Response:
        try:
            async with write_tx(ctx) as conn:
                row = await _locked(conn, ctx, resource, record_id, deleted=False)
                _check_version(row, if_match)
                if body.model_fields_set:  # an empty body changes nothing
                    await writer.update(
                        conn, write_context(ctx), record_id, body, row["updated_at"]
                    )
                payload, version = await _present(conn, ctx, resource, record_id)
                await _audit(conn, ctx, 200, (entity, record_id))
        except errors.UniqueViolation as error:
            raise _unique_conflict(writer, error) from None
        return Answer(200, payload, version).response()

    async def delete_record(ctx: Ctx, record_id: UUID, if_match: IfMatch = None) -> Response:
        async with write_tx(ctx) as conn:
            row = await _locked(conn, ctx, resource, record_id, deleted=False)
            _check_version(row, if_match)
            await writer.delete(conn, write_context(ctx), record_id)
            await _audit(conn, ctx, 204, (entity, record_id))
        return Response(status_code=204)

    async def restore_record(
        request: Request,
        ctx: Ctx,
        record_id: UUID,
        idempotency_key: IdempotencyKey = None,
    ) -> Response:
        async def work(conn: Connection) -> Answer:
            try:
                await _locked(conn, ctx, resource, record_id, deleted=True)
            except ApiError:
                # Not in the Papperskorg: a live record is already restored (a retry);
                # otherwise 404.
                await _locked(conn, ctx, resource, record_id, deleted=False)
            else:
                await writer.restore(conn, write_context(ctx), record_id)
            payload, version = await _present(conn, ctx, resource, record_id)
            await _audit(conn, ctx, 200, (entity, record_id))
            return Answer(200, payload, version)

        answer = await _idempotent_post(request, ctx, idempotency_key, None, work, writer)
        return answer.response()

    model = resource.model
    one = serializers.One[model]  # type: ignore[valid-type]
    tags = [resource.name]
    router.add_api_route(
        f"/{resource.name}",
        create_record,
        methods=["POST"],
        status_code=201,
        response_model=one,
        operation_id=f"create{title}",
        summary=f"Create a {resource.singular}",
        tags=tags,
        responses=WRITE_ERRORS,
    )
    router.add_api_route(
        f"/{resource.name}/{{record_id}}",
        update_record,
        methods=["PATCH"],
        response_model=one,
        operation_id=f"update{title}",
        summary=f"Change fields of a {resource.singular}",
        description="Only the fields in the body change; `null` clears a field.",
        tags=tags,
        responses={**WRITE_ERRORS, **NOT_FOUND, **PRECONDITION},
    )
    router.add_api_route(
        f"/{resource.name}/{{record_id}}",
        delete_record,
        methods=["DELETE"],
        status_code=204,
        response_class=Response,
        operation_id=f"delete{title}",
        summary=f"Move a {resource.singular} to the Papperskorg",
        description="A soft delete: the record can be restored. Nothing is ever erased.",
        tags=tags,
        responses={**WRITE_ERRORS, **NOT_FOUND, **PRECONDITION},
    )
    router.add_api_route(
        f"/{resource.name}/{{record_id}}/restore",
        restore_record,
        methods=["POST"],
        response_model=one,
        operation_id=f"restore{title}",
        summary=f"Restore a {resource.singular} from the Papperskorg",
        tags=tags,
        responses={**WRITE_ERRORS, **NOT_FOUND},
    )


# Built once per process and shared by every app (#368); it reads no settings or state.
@functools.cache
def build_write_router() -> APIRouter:
    router = APIRouter()
    for writer in WRITERS:
        _add_writer(router, writer)
    return router
