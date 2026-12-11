"""Idempotency keys and record versions of the public write API (#136), without a
database: the request hash, the key format and ETag / If-Match matching."""

from datetime import UTC, datetime, timedelta

import pytest

from crm.core.errors import ApiError
from crm.public_api.etags import etag, matches
from crm.public_api.idempotency import check_key, request_hash


def test_the_request_hash_ignores_key_order_and_whitespace() -> None:
    one = request_hash("POST", "/api/v1/companies", {"name": "Ängsbacka AB", "city": "Umeå"})
    two = request_hash("POST", "/api/v1/companies", {"city": "Umeå", "name": "Ängsbacka AB"})

    assert one == two
    assert len(one) == 32


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/api/v1/companies", {"name": "Ängsbacka AB", "city": "Luleå"}),
        ("POST", "/api/v1/people", {"name": "Ängsbacka AB", "city": "Umeå"}),
        ("PATCH", "/api/v1/companies", {"name": "Ängsbacka AB", "city": "Umeå"}),
        ("POST", "/api/v1/companies", {"name": "Ängsbacka AB"}),
    ],
)
def test_any_other_request_hashes_differently(method: str, path: str, body: dict) -> None:
    base = request_hash("POST", "/api/v1/companies", {"name": "Ängsbacka AB", "city": "Umeå"})

    assert request_hash(method, path, body) != base


@pytest.mark.parametrize(
    "key", ["a", "synk-2026-12-11-001", "4b5c2f1e-3d0a-4c1b-9f8e-7a6b5c4d3e2f", "~" * 255]
)
def test_visible_ascii_keys_up_to_255_characters_are_accepted(key: str) -> None:
    assert check_key(key) == key


@pytest.mark.parametrize("key", ["", "med mellanslag", "färsk", "k" * 256, "rad\nbrytning"])
def test_other_keys_get_422(key: str) -> None:
    with pytest.raises(ApiError) as raised:
        check_key(key)

    assert (raised.value.status, raised.value.code) == (422, "invalid_idempotency_key")


def test_an_etag_is_the_version_in_microseconds() -> None:
    at = datetime(2026, 12, 11, 10, 0, 0, 123456, tzinfo=UTC)

    assert etag(at) == '"1796983200123456"'
    assert etag(at + timedelta(microseconds=1)) == '"1796983200123457"'
    # The same instant in another zone is the same version.
    assert etag(at.astimezone(datetime.now().astimezone().tzinfo)) == etag(at)


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ('"1796983200123456"', True),
        ('W/"1796983200123456"', True),
        ('"1", "1796983200123456"', True),
        ("*", True),
        ('"1796983200123455"', False),
        ("1796983200123456", False),
        ("", False),
    ],
)
def test_if_match_names_the_current_version(header: str, expected: bool) -> None:
    assert matches(header, '"1796983200123456"') is expected
