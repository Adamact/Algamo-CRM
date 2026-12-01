"""The record-list cursor comes from the client: wrong-typed values are refused (#194)."""

import base64
import json
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from psycopg import sql

from crm.core.errors import ApiError
from crm.records.query import SortKey, decode_cursor, encode_cursor

ROW_ID = uuid.UUID("11111111-2222-4333-8444-555555555555")


def key(cast: str) -> SortKey:
    return SortKey("field", False, sql.SQL("t.field"), cast)


def cursor(payload: Any) -> str:
    return base64.urlsafe_b64encode(json.dumps(payload).encode()).rstrip(b"=").decode()


@pytest.mark.parametrize(
    ("cast", "value"),
    [
        ("text", "Älgamo"),
        ("numeric", Decimal("12.50")),
        ("numeric", 3),
        ("date", date(2026, 12, 1)),
        ("timestamptz", datetime(2026, 12, 1, 9, 30, tzinfo=UTC)),
        ("boolean", True),
        ("text", None),
        ("date", None),
    ],
)
def test_an_encoded_cursor_decodes(cast: str, value: Any) -> None:
    values, row_id = decode_cursor(encode_cursor([value], ROW_ID), [key(cast)])

    assert row_id == ROW_ID
    assert len(values) == 1


@pytest.mark.parametrize(
    ("cast", "value"),
    [
        ("text", 5),
        ("text", ["a"]),
        ("text", {"a": 1}),
        ("text", True),
        ("text", "a" + chr(0) + "b"),
        ("numeric", "tolv"),
        ("numeric", "NaN"),
        ("numeric", "Infinity"),
        ("numeric", "1e999999"),
        ("numeric", True),
        ("numeric", [1]),
        ("date", "igår"),
        ("date", 20261201),
        ("date", "2026-13-45"),
        ("timestamptz", "2026-12-01T25:00:00"),
        ("timestamptz", {"at": "now"}),
        ("boolean", "true"),
        ("boolean", 1),
    ],
)
def test_a_wrong_typed_value_is_an_invalid_cursor(cast: str, value: Any) -> None:
    with pytest.raises(ApiError) as caught:
        decode_cursor(cursor({"v": [value], "id": str(ROW_ID)}), [key(cast)])

    assert (caught.value.status, caught.value.code) == (400, "invalid_cursor")


@pytest.mark.parametrize(
    "payload",
    [
        ["not", "an", "object"],
        "text",
        {"v": ["a"]},
        {"v": ["a"], "id": 5},
        {"v": ["a"], "id": ["x"]},
        {"v": "a", "id": str(ROW_ID)},
        {"v": ["a", "b"], "id": str(ROW_ID)},
    ],
)
def test_a_malformed_payload_is_an_invalid_cursor(payload: Any) -> None:
    with pytest.raises(ApiError) as caught:
        decode_cursor(cursor(payload), [key("text")])

    assert (caught.value.status, caught.value.code) == (400, "invalid_cursor")
