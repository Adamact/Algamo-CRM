"""Header folding and fingerprints of saved mappings (#66) agree with the browser's
fold.ts: both are checked against the same vectors."""

import json
from pathlib import Path

import pytest

from crm.imports.mapping_templates import coverage, fingerprint, normalize_header

VECTORS = json.loads(
    (
        Path(__file__).resolve().parents[2]
        / "frontend/src/features/import/mapping/foldVectors.json"
    ).read_text(encoding="utf-8")
)


@pytest.mark.parametrize(("header", "folded"), VECTORS["headers"])
def test_headers_fold_like_the_browser(header: str, folded: str) -> None:
    assert normalize_header(header) == folded


def test_fingerprint_vector() -> None:
    case = VECTORS["fingerprint"]
    assert fingerprint(case["headers"]) == case["sha256"]


def test_fingerprint_ignores_order_case_and_folding() -> None:
    assert fingerprint(["Förnamn", "E-post"]) == fingerprint(["e post", "FORNAMN"])
    assert fingerprint(["Förnamn"]) != fingerprint(["Förnamn", "Telefon"])


def test_coverage_is_the_share_of_the_templates_headers() -> None:
    template = ["Förnamn", "Efternamn", "E-post", "Telefon", "Företag"]
    assert coverage(template, ["fornamn", "Efternamn", "E-post", "Telefon", "Ny kolumn"]) == 0.8
    assert coverage(template, ["Förnamn"]) == 0.2
    assert coverage([], ["Förnamn"]) == 0.0
