"""Inkommande formulär (#123): signature, due dates and the payload model."""

import ast
from datetime import UTC, datetime
from pathlib import Path

import pytest

from crm.calendar.working import WorkingCalendar
from crm.core.errors import ApiError
from crm.inbound import signature
from crm.inbound.due import reply_due_date
from crm.inbound.intake import split_name
from crm.inbound.payload import parse_payload

SECRET = "hemlig-nyckel-for-test"  # noqa: S105 - a test value
BODY = b'{"submission_id":"1","email":"anna@exempel.test"}'
NOW = 1_800_000_000
TZ = "Europe/Stockholm"


def test_a_correct_signature_verifies() -> None:
    header = signature.header_value(SECRET, NOW, BODY)
    assert header.startswith(f"t={NOW},v1=")
    assert signature.verify(header, BODY, [SECRET], NOW)
    # The previous secret, during the grace period.
    assert signature.verify(header, BODY, ["ny-nyckel", SECRET], NOW)


@pytest.mark.parametrize(
    "header",
    [
        None,
        "",
        "v1=abc",
        f"t={NOW}",
        f"t=abc,v1={'0' * 64}",
        f"t={NOW},v1={'0' * 64}",
        "x" * 2000,
    ],
)
def test_malformed_or_wrong_signatures_fail(header: str | None) -> None:
    assert not signature.verify(header, BODY, [SECRET], NOW)


def test_the_window_is_five_minutes_either_way() -> None:
    header = signature.header_value(SECRET, NOW, BODY)
    assert signature.verify(header, BODY, [SECRET], NOW + 300)
    assert signature.verify(header, BODY, [SECRET], NOW - 300)
    assert not signature.verify(header, BODY, [SECRET], NOW + 301)
    assert not signature.verify(header, BODY, [SECRET], NOW - 301)


def test_the_signature_covers_the_raw_body() -> None:
    header = signature.header_value(SECRET, NOW, BODY)
    assert not signature.verify(header, BODY + b" ", [SECRET], NOW)
    assert not signature.verify(header, BODY, ["en-annan"], NOW)


def test_the_documented_example_signature() -> None:
    # docs/integrations/inbound-forms.md shows this value; keep them in step.
    body = b'{"submission_id":"demo-1","email":"anna@exempel.test"}'
    assert signature.sign("exempelhemlighet", 1767225600, body) == (
        "3ae20af0b75bda763a9521289a40554b4ae7625f5e5a9eb8354759f5e2b4d6b8"
    )


@pytest.mark.parametrize(
    ("submitted", "due"),
    [
        # Thursday before Julafton: Julafton is not worked, 25-26 December a weekend.
        (datetime(2027, 12, 23, 13, 0, tzinfo=UTC), "2027-12-27"),
        # Thursday before Midsommarafton (25 June 2027).
        (datetime(2027, 6, 24, 9, 0, tzinfo=UTC), "2027-06-28"),
        # A Friday evening: the next working day is Monday.
        (datetime(2027, 3, 5, 17, 0, tzinfo=UTC), "2027-03-08"),
        # 23:30 UTC on a Monday is already Tuesday in Stockholm.
        (datetime(2027, 3, 1, 23, 30, tzinfo=UTC), "2027-03-03"),
        # Submitted on a Saturday: Monday.
        (datetime(2027, 3, 6, 10, 0, tzinfo=UTC), "2027-03-08"),
    ],
)
def test_a_lead_is_due_by_the_end_of_the_next_working_day(submitted: datetime, due: str) -> None:
    assert reply_due_date(WorkingCalendar(), TZ, submitted).isoformat() == due


def test_names_split_at_the_last_space() -> None:
    assert split_name("Anna Maria  Berg") == ("Anna Maria", "Berg")
    assert split_name("Åsa") == ("Åsa", None)
    assert split_name("  ") == (None, None)
    assert split_name(None) == (None, None)


def test_the_payload_ignores_unknown_fields_and_names_bad_ones() -> None:
    payload = parse_payload(
        {"submission_id": "1", "email": " Anna@Exempel.TEST ", "favoritfarg": "blå"}
    )
    assert payload.email == "anna@exempel.test"
    assert payload.lead_source_key == "other" and payload.unknown_lead_source is None
    with pytest.raises(ApiError) as caught:
        parse_payload({"email": "fel", "utm": {"source": "x" * 300}})
    assert caught.value.status == 422
    assert set(caught.value.details["fields"]) == {"submission_id", "email", "utm.source"}
    assert "fel" not in str(caught.value.details)
    unknown = parse_payload({"submission_id": "1", "email": "a@b.test", "lead_source": "radio"})
    assert (unknown.lead_source_key, unknown.unknown_lead_source) == ("other", "radio")


def test_the_inbound_package_never_reaches_the_mail_provider() -> None:
    """R1: processing a lead sends nothing. No module of crm.inbound imports crm.mail."""
    root = Path(__file__).resolve().parents[2] / "src" / "crm" / "inbound"
    for path in root.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith("crm.mail"), path.name
            if isinstance(node, ast.Import):
                assert not any(a.name.startswith("crm.mail") for a in node.names), path.name
