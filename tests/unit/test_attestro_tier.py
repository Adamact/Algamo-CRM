"""The Attestro tier suggestion (#48), from the vectors the TypeScript mirror shares."""

import json
from pathlib import Path

import pytest

from crm.kunder.attestro_tier import suggest_attestro_tier
from crm.kunder.field_templates.attestro import ATTESTRO, ATTESTRO_TIERS

CASES = json.loads(
    (Path(__file__).resolve().parents[1] / "fixtures" / "attestro_tier_cases.json").read_text(
        encoding="utf-8"
    )
)["cases"]


@pytest.mark.parametrize("case", CASES, ids=lambda c: str(c["invoices_per_month"]))
def test_boundaries(case: dict) -> None:
    assert suggest_attestro_tier(case["invoices_per_month"], ATTESTRO_TIERS) == case["expected"]


def test_the_hint_carries_the_same_thresholds() -> None:
    hint = ATTESTRO.hints["estimated_tier"]
    assert [(t["max"], t["value"]) for t in hint["tiers"]] == list(ATTESTRO_TIERS)
    options = next(f for f in ATTESTRO.fields if f.key == "estimated_tier").options
    assert {v for v, _ in options} == {*(v for _, v in ATTESTRO_TIERS), hint["above"]}
