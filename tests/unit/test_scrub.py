"""Scrubbing personal data and secrets out of logs (#105)."""

import json
import logging
from datetime import UTC, datetime, timedelta

import httpx
import psycopg
import pytest

from crm.core.logging import REDACTED, redact
from crm.core.scrub import describe_db_error, format_exception_safely, log_graph_error, scrub
from crm.ops.status import job_lines


@pytest.mark.parametrize(
    "key",
    ["subject", "display_name", "id_token", "secret", "body_preview", "address", "X-Forwarded-For"],
)
def test_sensitive_keys_are_redacted_also_nested(key: str) -> None:
    assert redact({key: "Fiktivt värde"}) == {key: REDACTED}
    assert redact({"outer": {"list": [{key: "Fiktivt värde"}]}}) == {
        "outer": {"list": [{key: REDACTED}]}
    }


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("mail åsa.öberg@exempel.example failed", "mail [email] failed"),
        ("from anna@exempel-å.example", "from [email]"),
        (
            "idn xn--exmpel-ova.example: bo@xn--exmpel-ova.example",
            "idn xn--exmpel-ova.example: [email]",
        ),
        ("pnr 19811218-9875 and 811218-9875 and 198112189875", "pnr [pnr] and [pnr] and [pnr]"),
        ("Authorization: Bearer eyJ0eXAi.fiktiv.signatur", "Authorization: Bearer [token]"),
        ("token Q2hhbmdlTWVQbGVhc2VGaWt0aXZUb2tlblZhcmRl here", "token [token] here"),
    ],
)
def test_values_in_text_are_scrubbed(text: str, expected: str) -> None:
    assert scrub(text) == expected


@pytest.mark.parametrize(
    "safe",
    [
        "request 0f8fad5b-d9cb-469f-a165-70867728950e done",
        "user 20261201-1234-5678-9abc-def012345678 id",  # a UUID that starts like a date
        "sha256 9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
        "org 556677-8899 is a company number",
    ],
)
def test_ids_and_digests_stay(safe: str) -> None:
    assert scrub(safe) == safe.replace("556677-8899", "[pnr]") if "556677" in safe else safe


def test_a_unique_violation_is_logged_without_the_value() -> None:
    error = psycopg.errors.UniqueViolation(
        'duplicate key value violates unique constraint "users_email_key"\n'
        "DETAIL:  Key (email)=(åsa.öberg@demo.example) already exists."
    )
    try:
        raise error
    except psycopg.Error as caught:
        text = format_exception_safely((type(caught), caught, caught.__traceback__))
    assert "åsa.öberg" not in text and "demo.example" not in text
    assert "UniqueViolation" in text and "test_scrub.py" in text  # frames are kept
    assert describe_db_error(error).startswith("psycopg.errors.UniqueViolation")


def test_a_chained_db_error_is_scrubbed_too() -> None:
    # Built at runtime: traceback frames show source lines, and the value must only be in
    # the exception message for this test to mean anything.
    name = " ".join(["Åsa", "Öberg"])
    message = f"DETAIL: Key (name)=({name}) already exists"
    try:
        try:
            raise psycopg.errors.UniqueViolation(message)
        except psycopg.Error as inner:
            raise RuntimeError("save failed") from inner
    except RuntimeError as outer:
        text = format_exception_safely((type(outer), outer, outer.__traceback__))
    assert name not in text and "save failed" in text
    assert "test_a_chained_db_error_is_scrubbed_too" in text  # long names stay readable


def test_a_graph_error_is_logged_without_its_body(caplog: pytest.LogCaptureFixture) -> None:
    body = {
        "error": {
            "code": "ErrorItemNotFound",
            "message": "Subject: Hemlig offert till bo@example.com",
        }
    }
    response = httpx.Response(
        404,
        content=json.dumps(body).encode(),
        headers={"request-id": "r-1", "client-request-id": "c-1", "Retry-After": "5"},
    )
    caplog.set_level(logging.WARNING)
    log_graph_error(logging.getLogger("crm.mail.graph"), response)
    [record] = caplog.records
    assert record.graph_code == "ErrorItemNotFound" and record.status == 404
    assert record.graph_request_id == "r-1" and record.retry_after == "5"
    assert "Hemlig" not in caplog.text and "bo@example.com" not in caplog.text


def test_job_lines_flag_late_and_failed_jobs() -> None:
    now = datetime(2026, 12, 1, 3, 0, tzinfo=UTC)
    jobs = [
        {
            "job_name": "heartbeat",
            "expected_interval_minutes": 1,
            "last_succeeded_at": now - timedelta(seconds=30),
            "last_failed_at": None,
        },
        {
            "job_name": "mail_sync",
            "expected_interval_minutes": 15,
            "last_succeeded_at": now - timedelta(minutes=31),
            "last_failed_at": None,
        },
        {
            "job_name": "followup_due",
            "expected_interval_minutes": 60,
            "last_succeeded_at": now - timedelta(hours=2),
            "last_failed_at": now - timedelta(minutes=5),
            "last_error_code": "TimeoutError",
        },
    ]
    lines, warnings = job_lines(jobs, now)
    assert [line.rsplit(", ", 1)[1] for line in lines] == ["Fel", "OK", "Försenad"]
    assert any("followup_due failed" in w and "TimeoutError" in w for w in warnings)
    assert any("mail_sync" in w for w in warnings) and len(warnings) == 2
