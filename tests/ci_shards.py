"""Splits the integration suite into parallel CI shards (#364).

CI runs `pytest -m integration` once per shard with `CRM_TEST_SHARD=<i>` (1-based) and
`CRM_TEST_SHARDS=<n>`; each run keeps only its own share of the test modules. Whole
modules move together, so module-scoped fixtures and a module's ordering stay intact.
Without the two variables nothing is deselected: a local run still runs everything.

The split is a pure function of the collected test ids, so every shard (and every xdist
worker in it) computes the same plan, and every module lands in exactly one shard.
"""

from collections.abc import Mapping

SHARD_VAR = "CRM_TEST_SHARD"
SHARDS_VAR = "CRM_TEST_SHARDS"


def shard_from_env(environ: Mapping[str, str]) -> tuple[int, int] | None:
    """`(index, total)` with a 1-based index, or None when sharding is off."""
    index, total = environ.get(SHARD_VAR, "").strip(), environ.get(SHARDS_VAR, "").strip()
    if not index and not total:
        return None
    try:
        shard, shards = int(index), int(total)
    except ValueError:
        raise ValueError(f"{SHARD_VAR} and {SHARDS_VAR} must both be integers") from None
    if not 1 <= shard <= shards:
        raise ValueError(f"{SHARD_VAR}={shard} is outside 1..{SHARDS_VAR}={shards}")
    return shard, shards


def assign(sizes: Mapping[str, int], shards: int) -> dict[str, int]:
    """Module -> 1-based shard. Largest module first onto the shard with the fewest tests so
    far (ties to the lower shard, modules of equal size by name), which keeps the shards
    within one module's size of each other."""
    loads = [0] * shards
    plan: dict[str, int] = {}
    for module, size in sorted(sizes.items(), key=lambda item: (-item[1], item[0])):
        lightest = min(range(shards), key=lambda i: (loads[i], i))
        plan[module] = lightest + 1
        loads[lightest] += size
    return plan
