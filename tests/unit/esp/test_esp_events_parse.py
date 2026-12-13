"""Parsing ESP webhook bodies and checking the bearer token (#142). Fictional data (R2)."""

from datetime import UTC, datetime

import pytest

from crm.newsletter.esp_events import (
    MAX_EVENTS_PER_REQUEST,
    InvalidPayload,
    parse_events,
    token_hash,
    token_matches,
)


def test_brevo_event_names_map_to_ours() -> None:
    names = ["unsubscribed", "hard_bounce", "hardBounce", "soft_bounce", "spam", "list_addition"]
    events = parse_events([{"event": name, "email": "a@exempel.test"} for name in names])
    assert [e.event_type for e in events] == [
        "unsubscribed",
        "hard_bounce",
        "hard_bounce",
        "soft_bounce",
        "spam",
        "list_addition",
    ]


def test_an_unknown_event_is_other_and_a_bad_address_is_none() -> None:
    (event,) = parse_events({"event": "opened", "email": "inte en adress"})
    assert (event.event_type, event.email) == ("other", None)


def test_the_address_is_normalized_and_the_time_read_from_the_timestamp() -> None:
    (event,) = parse_events(
        {"event": "spam", "email": " Anna@Exempel.TEST ", "ts_event": 1765620000}
    )
    assert event.email == "anna@exempel.test"
    assert event.occurred_at == datetime.fromtimestamp(1765620000, UTC)
    (millis,) = parse_events(
        {"event": "spam", "email": "a@exempel.test", "ts_epoch": 1765620000123}
    )
    assert millis.occurred_at is not None and millis.occurred_at.year == 2025


def test_the_key_is_the_same_for_the_same_event_in_any_key_order() -> None:
    (a,) = parse_events({"event": "unsubscribed", "email": "a@exempel.test", "ts": 1})
    (b,) = parse_events({"ts": 1, "email": "a@exempel.test", "event": "unsubscribed"})
    (c,) = parse_events({"event": "unsubscribed", "email": "a@exempel.test", "ts": 2})
    assert a.key == b.key != c.key


@pytest.mark.parametrize(
    "raw", [[], "text", [1], [{"event": "spam"}] * (MAX_EVENTS_PER_REQUEST + 1)]
)
def test_bodies_that_are_not_events_are_refused(raw: object) -> None:
    with pytest.raises(InvalidPayload):
        parse_events(raw)


def test_the_token_must_be_a_bearer_with_the_stored_hash() -> None:
    stored = token_hash("fiktiv-webhook-token")
    assert token_matches("Bearer fiktiv-webhook-token", stored)
    assert token_matches("bearer  fiktiv-webhook-token ", stored)
    assert not token_matches("Bearer fiktiv-annan-token", stored)
    assert not token_matches("Basic fiktiv-webhook-token", stored)
    assert not token_matches(None, stored)
    assert not token_matches("Bearer fiktiv-webhook-token", None)
