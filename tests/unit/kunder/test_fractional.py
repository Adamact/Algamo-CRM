"""Fractional-index keys for the kanban order (#37)."""

import random

import pytest

from crm.kunder.fractional import InvalidKey, key_between


def test_appending_and_prepending_keep_order() -> None:
    keys = [key_between(None, None)]
    for _ in range(200):
        keys.append(key_between(keys[-1], None))
    for _ in range(200):
        keys.insert(0, key_between(None, keys[0]))
    assert keys == sorted(keys)
    assert len(set(keys)) == len(keys)
    assert max(len(k) for k in keys) < 10


def test_inserting_between_neighbours_forever() -> None:
    rng = random.Random(37)
    keys = [key_between(None, None)]
    for _ in range(2000):
        index = rng.randint(0, len(keys))
        before = keys[index - 1] if index > 0 else None
        after = keys[index] if index < len(keys) else None
        key = key_between(before, after)
        assert (before is None or before < key) and (after is None or key < after)
        keys.insert(index, key)
    assert keys == sorted(keys)
    assert all(len(k) < 40 for k in keys)


def test_bad_input_is_refused() -> None:
    for a, b in (("a2", "a1"), ("a1", "a1"), ("a10", None), ("ä", None), ("x", None)):
        with pytest.raises(InvalidKey):
            key_between(a, b)
