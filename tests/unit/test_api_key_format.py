"""API key format and hashing (#135): `algcrm_<8-char prefix>_<43-char base62 secret>`,
stored only as a SHA-256, compared in constant time."""

import hashlib
import re

import pytest

from crm.core.scrub import scrub
from crm.public_api import keys


def test_a_new_key_has_the_documented_shape() -> None:
    new = keys.generate_key()

    assert re.fullmatch(r"algcrm_[0-9A-Za-z]{8}_[0-9A-Za-z]{43}", new.key)
    assert new.key.split("_")[1] == new.prefix
    assert keys.parse_prefix(new.key) == new.prefix


def test_only_the_sha256_of_the_whole_key_is_kept() -> None:
    new = keys.generate_key()

    assert new.hash == hashlib.sha256(new.key.encode()).digest()
    assert len(new.hash) == 32
    assert new.key.encode() not in new.hash


def test_keys_and_prefixes_are_random() -> None:
    generated = [keys.generate_key() for _ in range(200)]

    assert len({k.key for k in generated}) == 200
    assert len({k.prefix for k in generated}) == 200


def test_the_secret_carries_256_bits() -> None:
    # 62**43 > 2**256: every 32-byte value fits, and the largest one needs all 43 digits.
    assert 62**keys.SECRET_LENGTH > 2 ** (8 * keys.SECRET_BYTES)
    assert len(keys.base62(b"\xff" * 32, keys.SECRET_LENGTH)) == keys.SECRET_LENGTH
    assert keys.base62(b"\x00" * 32, keys.SECRET_LENGTH) == "0" * keys.SECRET_LENGTH


def test_base62_round_trips() -> None:
    data = bytes(range(32))
    encoded = keys.base62(data, keys.SECRET_LENGTH)

    number = 0
    for char in encoded:
        number = number * 62 + keys.BASE62.index(char)
    assert number.to_bytes(32, "big") == data


def test_base62_refuses_a_value_that_does_not_fit() -> None:
    with pytest.raises(ValueError, match="does not fit"):
        keys.base62(b"\xff" * 33, keys.SECRET_LENGTH)


@pytest.mark.parametrize(
    "candidate",
    [
        "",
        "algcrm_",
        "algcrm_abcdefgh",
        "algcrm_abcdefg_" + "a" * 43,  # prefix too short
        "algcrm_abcdefgh_" + "a" * 42,  # secret too short
        "algcrm_abcdefgh_" + "a" * 44,  # secret too long
        "algcrm_abcdéfgh_" + "a" * 43,  # not base62
        "ALGCRM_abcdefgh_" + "a" * 43,
        "algcrm_abcdefgh_" + "a" * 42 + "-",
        " algcrm_abcdefgh_" + "a" * 43,
    ],
)
def test_malformed_keys_have_no_prefix(candidate: str) -> None:
    assert keys.parse_prefix(candidate) is None


def test_matches_compares_the_hash() -> None:
    new = keys.generate_key()
    other = keys.generate_key(prefix=new.prefix)

    assert keys.matches(new.key, new.hash)
    assert not keys.matches(other.key, new.hash)
    assert keys.matches(new.key, memoryview(new.hash))  # as psycopg returns bytea


def test_a_key_in_a_log_line_is_scrubbed() -> None:
    new = keys.generate_key()

    assert new.key not in scrub(f"calling with {new.key}")
    assert new.key not in scrub(f"Authorization: Bearer {new.key}")
