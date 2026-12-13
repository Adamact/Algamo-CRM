"""System-defined values (#134): every `system_key` a template seeds has its translation in
both catalogues, and the Swedish one is the text the template stores."""

import json
from pathlib import Path

import pytest

from crm.kunder.company_entity import INDUSTRY, LEAD_SOURCE, STATUS
from crm.kunder.options import OptionSeed, option_system_key
from crm.kunder.person_entity import OUTREACH
from crm.kunder.pipeline_templates import PIPELINE_TEMPLATES
from crm.kunder.pipelines_admin import BLANK_STAGES

LOCALES = Path(__file__).resolve().parents[2] / "frontend" / "src" / "i18n" / "locales"
KEYS_MODULE = Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "systemValues.ts"


def _catalogue(locale: str) -> dict[str, str]:
    data = json.loads((LOCALES / f"{locale}.json").read_text(encoding="utf-8"))
    flat: dict[str, str] = {}

    def walk(node: dict[str, object], prefix: str) -> None:
        for key, value in node.items():
            if isinstance(value, dict):
                walk(value, f"{prefix}{key}.")
            else:
                flat[f"{prefix}{key}"] = str(value)

    walk(data["systemValues"], "")
    return flat


def _seeded() -> dict[str, str]:
    """Every seeded system_key with the Swedish text stored with it."""
    seeded: dict[str, str] = {}
    for template, spec in PIPELINE_TEMPLATES.items():
        seeded[f"pipelines.{template}"] = spec.sv
        for stage in spec.stages:
            seeded[stage.system_key] = stage.sv
    for stage in BLANK_STAGES:
        seeded[stage.system_key] = stage.sv
    lists: list[tuple[str, str, list[OptionSeed]]] = [
        *(("company", "status", opts) for opts in STATUS.values()),
        ("company", "industry", INDUSTRY),
        *(("company", "lead_source", opts) for opts in LEAD_SOURCE.values()),
        *(("person", "outreach_status", opts) for opts in OUTREACH.values()),
    ]
    for object_type, field_key, options in lists:
        for option in options:
            key = option_system_key(object_type, field_key, option)
            assert seeded.get(key, option.label) == option.label, f"{key}: two Swedish texts"
            seeded[key] = option.label
    return seeded


def test_one_key_means_one_text_in_every_template() -> None:
    stages: dict[str, str] = {}
    for spec in [*PIPELINE_TEMPLATES.values()]:
        for stage in spec.stages:
            assert stages.setdefault(stage.system_key, stage.sv) == stage.sv, stage.key
    _seeded()  # raises on an option value with two labels and no own key


@pytest.mark.parametrize("locale", ["sv", "en"])
def test_every_seeded_key_has_a_translation(locale: str) -> None:
    catalogue = _catalogue(locale)
    missing = sorted(set(_seeded()) - set(catalogue))
    assert missing == []
    assert sorted(set(catalogue) - set(_seeded())) == [], "translations nothing seeds"


def test_the_swedish_translation_is_the_stored_text() -> None:
    catalogue = _catalogue("sv")
    assert {key: catalogue[key] for key in _seeded()} == _seeded()


def test_the_frontend_lists_every_key() -> None:
    source = KEYS_MODULE.read_text(encoding="utf-8")
    assert [k for k in _seeded() if f"'systemValues.{k}'" not in source] == []
