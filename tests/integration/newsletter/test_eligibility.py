"""The audience predicate and the batch-draft skip reason (#138), against a real Postgres:
who is in `newsletter_audience_sql`, one test per way of being left out, and
`batch_draft_skip_reason`."""

import uuid
from datetime import date
from typing import Any

import pytest

from crm.core.errors import ApiError
from crm.newsletter import consent
from crm.newsletter.eligibility import batch_draft_skip_reason, is_suppressed
from integration.conftest import AppConnection

from .conftest import Side, World, address

pytestmark = pytest.mark.integration

TEXT = "Ja tack, jag vill få nyhetsbrevet från Exempelbolaget."


async def subscribe(
    world: World, side: Side, person: uuid.UUID | None, email: str
) -> dict[str, Any]:
    """A confirmed double opt-in for the address."""

    async def work(conn: AppConnection) -> dict[str, Any]:
        row = await consent.record_signup(
            conn,
            world.settings,
            side.id,
            email=email,
            person_id=person,
            consent_text=TEXT,
            consent_text_version="2026-11",
            source="website_form",
        )
        return await consent.confirm_double_opt_in(conn, side.id, row["id"])

    return await world.run(side, work)


async def existing_customer(world: World, side: Side, person: uuid.UUID) -> dict[str, Any]:
    return await world.run(
        side,
        lambda conn: consent.set_existing_customer(
            conn,
            world.settings,
            side.id,
            person,
            customer_since=date(2024, 3, 1),
            opt_out_offered=True,
            actor_user_id=side.member,
        ),
        side.member,
    )


async def test_a_confirmed_double_opt_in_is_in_the_audience(world: World) -> None:
    email = address("anna")
    person = await world.person(world.a, email, first_name="Anna")
    await subscribe(world, world.a, person, email)

    assert await world.audience(world.a) == {person}
    assert await world.audience(world.b) == set()


async def test_a_contact_whose_only_basis_is_legitimate_interest_is_never_in_it(
    world: World,
) -> None:
    await world.person(world.a, address("kall"), legal_basis="legitimate_interest")
    await world.person(world.a, address("samtycke"), first_name="Bo", legal_basis="consent")

    assert await world.audience(world.a) == set()


async def test_a_do_not_contact_person_is_never_in_it(world: World) -> None:
    email = address("kontaktainte")
    person = await world.person(world.a, email)
    await subscribe(world, world.a, person, email)
    async with world.tx(world.a, world.a.admin) as conn:
        await conn.execute("update people set do_not_contact = true where id = %s", (person,))

    assert await world.audience(world.a) == set()


async def test_a_soft_deleted_person_is_never_in_it(world: World) -> None:
    email = address("borttagen")
    person = await world.person(world.a, email)
    await subscribe(world, world.a, person, email)
    async with world.tx(world.a, world.a.member) as conn:
        await conn.execute(
            "update people set deleted_at = now(), deleted_by_user_id = %s where id = %s",
            (world.a.member, person),
        )

    assert await world.audience(world.a) == set()


async def test_a_pending_consent_is_not_enough(world: World) -> None:
    email = address("vantar")
    person = await world.person(world.a, email)
    await world.run(
        world.a,
        lambda conn: consent.record_signup(
            conn,
            world.settings,
            world.a.id,
            email=email,
            person_id=person,
            consent_text=TEXT,
            consent_text_version="2026-11",
            source="website_form",
        ),
    )

    assert await world.audience(world.a) == set()


async def test_an_expired_consent_is_not_enough(world: World) -> None:
    email = address("utgangen")
    person = await world.person(world.a, email)

    async def signup(conn: AppConnection) -> dict[str, Any]:
        return await consent.record_signup(
            conn,
            world.settings,
            world.a.id,
            email=email,
            person_id=person,
            consent_text=TEXT,
            consent_text_version="2026-11",
            source="website_form",
        )

    first = await world.run(world.a, signup)
    await world.run(world.a, signup)  # a second signup lets the first one expire
    [old] = await world.rows(
        world.a, "select status, expired_at from marketing_consents where id = %s", (first["id"],)
    )

    assert old["status"] == "expired" and old["expired_at"] is not None
    assert await world.audience(world.a) == set()
    with pytest.raises(ApiError) as refused:
        await world.run(
            world.a, lambda conn: consent.confirm_double_opt_in(conn, world.a.id, first["id"])
        )
    assert refused.value.code == "newsletter_consent_not_pending"


async def test_an_open_suppression_keeps_a_confirmed_subscriber_out(world: World) -> None:
    email = address("spärrad")
    person = await world.person(world.a, email)
    await subscribe(world, world.a, person, email)
    # The suppression is written directly, as a sync would find it, without ending the
    # consent: the predicate itself must keep the person out.
    async with world.tx(world.a) as conn:
        hashed = await conn.execute(
            "select email_hash from marketing_consents where person_id = %s", (person,)
        )
        row = await hashed.fetchone()
        assert row is not None
        await conn.execute(
            "insert into marketing_suppressions (organization_id, email_hash, reason, source)"
            " values (%s, %s, 'hard_bounce', 'esp_bounce')",
            (world.a.id, row["email_hash"]),
        )

    assert await world.audience(world.a) == set()


async def test_an_existing_customer_is_in_it_while_the_company_is_a_customer(
    world: World,
) -> None:
    person = await world.person(world.a, address("kund"), company=world.a.customer)
    await existing_customer(world, world.a, person)
    assert await world.audience(world.a) == {person}

    async with world.tx(world.a, world.a.admin) as conn:
        await conn.execute(
            "update companies set status = 'former_customer' where id = %s", (world.a.customer,)
        )

    assert await world.audience(world.a) == set()


async def test_a_won_deal_makes_the_company_a_customer(world: World) -> None:
    person = await world.person(world.a, address("affar"), company=world.a.prospect)
    with pytest.raises(ApiError) as refused:
        await existing_customer(world, world.a, person)
    assert refused.value.code == "company_not_customer"

    async with world.tx(world.a, world.a.admin) as conn:
        await conn.execute(
            "insert into deals (organization_id, name, pipeline_id, stage_id, currency,"
            " position, company_id) values (%s, 'Årsavtal', %s, %s, 'SEK', 'a', %s)",
            (world.a.id, world.a.pipeline, world.a.won_stage, world.a.prospect),
        )
    await existing_customer(world, world.a, person)

    assert await world.audience(world.a) == {person}


async def test_the_consent_counts_only_for_the_primary_address_it_was_given_for(
    world: World,
) -> None:
    email = address("forsta")
    person = await world.person(world.a, email)
    await subscribe(world, world.a, person, email)
    async with world.tx(world.a, world.a.member) as conn:
        await conn.execute(
            "update person_emails set is_primary = false where person_id = %s", (person,)
        )
        await conn.execute(
            "insert into person_emails (organization_id, person_id, email, is_primary)"
            " values (%s, %s, %s, true)",
            (world.a.id, person, address("andra")),
        )

    assert await world.audience(world.a) == set()


async def test_skip_reasons_for_batch_drafts(world: World) -> None:
    a = world.a
    fine = await world.person(a, address("fin"), first_name="Fin")
    no_email = await world.person(a, None, first_name="Utan")
    blocked = await world.person(
        a, address("blockerad"), first_name="Blockerad", do_not_contact=True
    )
    uninterested = await world.person(
        a, address("ointresserad"), first_name="Ointresserad", outreach_status="not_interested"
    )
    deleted = await world.person(a, address("raderad"), first_name="Raderad")
    suppressed_email = address("avregistrerad")
    suppressed = await world.person(a, suppressed_email, first_name="Avregistrerad")
    async with world.tx(a, a.member) as conn:
        await conn.execute(
            "update people set deleted_at = now(), deleted_by_user_id = %s where id = %s",
            (a.member, deleted),
        )
        await consent.suppress(
            conn,
            world.settings,
            a.id,
            suppressed_email.upper(),
            reason="unsubscribed",
            source="esp_unsubscribe",
            actor_user_id=None,
        )

    async def reasons(conn: AppConnection) -> dict[uuid.UUID, str | None]:
        return {
            person: await batch_draft_skip_reason(conn, world.settings, a.id, person)
            for person in (fine, no_email, blocked, uninterested, deleted, suppressed)
        }

    found = await world.run(a, reasons)

    assert found == {
        fine: None,
        no_email: "no_email",
        blocked: "do_not_contact",
        uninterested: "not_interested",
        deleted: "deleted",
        suppressed: "suppressed",
    }
    # Another organization's contact is not there at all.
    assert (
        await world.run(
            world.b, lambda conn: batch_draft_skip_reason(conn, world.settings, world.b.id, fine)
        )
        == "deleted"
    )


async def test_is_suppressed_matches_any_spelling_and_only_in_its_organization(
    world: World,
) -> None:
    email = address("stavning")
    await world.run(
        world.a,
        lambda conn: consent.suppress(
            conn,
            world.settings,
            world.a.id,
            email,
            reason="complaint",
            source="esp_complaint",
            actor_user_id=None,
        ),
    )

    found = await world.run(
        world.a, lambda conn: is_suppressed(conn, world.settings, world.a.id, f" {email.upper()} ")
    )
    elsewhere = await world.run(
        world.b, lambda conn: is_suppressed(conn, world.settings, world.b.id, email)
    )
    nonsense = await world.run(
        world.a, lambda conn: is_suppressed(conn, world.settings, world.a.id, "inte en adress")
    )

    assert found is not None and found.reason == "complaint"
    assert elsewhere is None and nonsense is None
