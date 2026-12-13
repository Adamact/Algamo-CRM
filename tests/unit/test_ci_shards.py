"""The CI shard split of the integration suite (#364)."""

from collections import Counter

import pytest

from ci_shards import assign, shard_from_env


def test_sharding_is_off_without_the_variables() -> None:
    assert shard_from_env({}) is None
    assert shard_from_env({"CRM_TEST_SHARD": " ", "CRM_TEST_SHARDS": ""}) is None
    assert shard_from_env({"CRM_TEST_SHARD": "2", "CRM_TEST_SHARDS": "3"}) == (2, 3)


@pytest.mark.parametrize(
    "env",
    [
        {"CRM_TEST_SHARD": "1"},
        {"CRM_TEST_SHARDS": "3"},
        {"CRM_TEST_SHARD": "0", "CRM_TEST_SHARDS": "3"},
        {"CRM_TEST_SHARD": "4", "CRM_TEST_SHARDS": "3"},
        {"CRM_TEST_SHARD": "a", "CRM_TEST_SHARDS": "3"},
    ],
)
def test_a_half_or_wrong_setting_is_refused_rather_than_running_nothing(
    env: dict[str, str],
) -> None:
    with pytest.raises(ValueError):
        shard_from_env(env)


def test_every_module_lands_in_exactly_one_shard_and_the_shards_are_even() -> None:
    sizes = {f"tests/integration/test_{i:03d}.py": 1 + (i * 7) % 36 for i in range(166)}
    plan = assign(sizes, 3)
    assert set(plan) == set(sizes) and set(plan.values()) == {1, 2, 3}
    loads = Counter[int]()
    for module, shard in plan.items():
        loads[shard] += sizes[module]
    assert sum(loads.values()) == sum(sizes.values())
    assert max(loads.values()) - min(loads.values()) <= max(sizes.values())
    # The same input always gives the same plan, whatever order it comes in.
    assert assign(dict(reversed(list(sizes.items()))), 3) == plan


def test_more_shards_than_modules_leaves_some_empty() -> None:
    assert assign({"a.py": 3, "b.py": 1}, 3) == {"a.py": 1, "b.py": 2}
