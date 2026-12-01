"""Every catalogue key the entity registry sends to the frontend exists in sv.json and is
listed in frontend/src/components/timeline/registryLabels.ts (for check-i18n)."""

import json
import re
from pathlib import Path

from crm.api.meta import entity_meta
from crm.entities.registry import REGISTRY

ROOT = Path(__file__).resolve().parents[2]
CATALOG = ROOT / "frontend/src/i18n/locales/sv.json"
LISTED = ROOT / "frontend/src/components/timeline/registryLabels.ts"


def _registry_keys() -> set[str]:
    keys: set[str] = set()
    for entity in REGISTRY:
        meta = entity_meta(entity)
        keys |= {meta["singular_key"], meta["definite_key"]}
        for spec in meta["fields"].values():
            keys.add(spec["label_key"])
            keys |= set((spec["options"] or {}).values())
        # Field groups on record pages and in column choosers (#35).
        keys |= {spec.group for spec in entity.fields.values() if spec.group}
    return keys


def _catalog_strings() -> set[str]:
    def walk(node: object, prefix: str) -> set[str]:
        if isinstance(node, dict):
            return set().union(*(walk(v, f"{prefix}{k}.") for k, v in node.items()), set())
        return {prefix[:-1]}

    return walk(json.loads(CATALOG.read_text(encoding="utf-8")), "")


def test_every_registry_key_has_a_swedish_text() -> None:
    assert _registry_keys() - _catalog_strings() == set()


def test_registry_labels_ts_lists_exactly_the_registry_keys() -> None:
    listed = set(re.findall(r"^\s+'([^']+)',$", LISTED.read_text(encoding="utf-8"), re.M))
    assert listed == _registry_keys()
