"""The newsletter vocabulary (#138) agrees with the migration's check constraints, every
withdrawal leaves a suppression and every suppression ends a consent, and the audience
predicate composes to the conditions it promises. No database."""

import re
import uuid
from pathlib import Path

from psycopg import sql

from crm.gdpr import erasure
from crm.newsletter import terms
from crm.newsletter.eligibility import newsletter_audience_sql

MIGRATION = Path(__file__).resolve().parents[2] / "migrations" / "0055_newsletter_consent.sql"


def _check_values(column: str) -> tuple[str, ...]:
    text = MIGRATION.read_text(encoding="utf-8")
    match = re.search(rf"\b{column} in \(([^)]*)\)", text)
    assert match, column
    return tuple(re.findall(r"'([a-z_]+)'", match.group(1)))


def test_the_vocabulary_matches_the_check_constraints() -> None:
    assert _check_values("channel") == (terms.CHANNEL,)
    assert _check_values("basis") == terms.BASES
    assert _check_values("status") == terms.STATUSES
    assert _check_values("source") == terms.SOURCES
    assert _check_values("withdrawal_source") == terms.WITHDRAWAL_SOURCES
    assert _check_values("reason") == terms.REASONS


def test_every_withdrawal_leaves_a_suppression_and_back() -> None:
    assert set(terms.REASON_FOR_WITHDRAWAL) == set(terms.WITHDRAWAL_SOURCES)
    assert set(terms.REASON_FOR_WITHDRAWAL.values()) <= set(terms.REASONS)
    assert set(terms.WITHDRAWAL_FOR_REASON) == set(terms.REASONS)
    assert set(terms.WITHDRAWAL_FOR_REASON.values()) <= set(terms.WITHDRAWAL_SOURCES)
    for source, reason in terms.REASON_FOR_WITHDRAWAL.items():
        assert terms.WITHDRAWAL_FOR_REASON[reason] == source


def test_the_active_statuses_are_statuses() -> None:
    assert set(terms.ACTIVE) < set(terms.STATUSES)
    assert terms.SKIP_REASONS[-1] == "suppressed"


def test_the_purge_reason_is_not_offered_to_admins() -> None:
    assert erasure.UNCONFIRMED_SIGNUP_PURGE in erasure.ALL_REASONS
    assert erasure.UNCONFIRMED_SIGNUP_PURGE not in erasure.REASONS
    assert "marketing_consents" in erasure.ERASABLE_TABLES
    assert "marketing_suppressions" not in erasure.ERASABLE_TABLES


def test_the_audience_predicate_composes_the_promised_conditions() -> None:
    org = uuid.uuid4()
    composed = newsletter_audience_sql(org)

    assert isinstance(composed, sql.Composed)
    text = composed.as_string(None)
    flat = " ".join(text.split())
    assert org.hex in flat.replace("-", "")
    for condition in (
        "deleted_at is null",
        "merged_into_id is null",
        "do_not_contact",
        "is_primary",
        "marketing_suppressions",
        "lifted_at is null",
        "'confirmed'",
        "'double_opt_in'",
        "'existing_customer'",
        "'customer'",
    ):
        assert condition in flat, condition
    assert "legitimate_interest" not in flat and "legal_basis" not in flat
