import pytest
from pydantic import BaseModel, ValidationError

from crm.api.org_settings import GeneralPatch
from crm.tenant.settings import (
    SettingsSectionError,
    register_settings_section,
    settings_section,
    unregister_settings_section,
)

STAMP = "2026-03-01T10:00:00+00:00"


class Example(BaseModel):
    days: int = 3
    note: str = "standard"


def test_sections_register_once_and_need_defaults() -> None:
    register_settings_section("unitExample", Example)
    try:
        assert settings_section("unitExample").model is Example
        with pytest.raises(SettingsSectionError, match="already registered"):
            register_settings_section("unitExample", Example)
    finally:
        unregister_settings_section("unitExample")

    class NoDefaults(BaseModel):
        days: int

    with pytest.raises(SettingsSectionError, match="needs a default"):
        register_settings_section("unitBroken", NoDefaults)


def test_defaults_for_an_empty_section() -> None:
    assert Example.model_validate({}) == Example(days=3, note="standard")


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"name": "A"}, "name"),
        ({"name": "x" * 101}, "name"),
        ({"time_zone": "Mars/Olympus"}, "time_zone"),
        ({"currency": "SEKK"}, "currency"),
        ({"accent_color": "neon"}, "accent_color"),
        ({"kind": "kommun"}, "kind"),
        ({"default_locale": "fi"}, "default_locale"),
    ],
)
def test_general_patch_rejects(body: dict[str, str], field: str) -> None:
    with pytest.raises(ValidationError) as error:
        GeneralPatch.model_validate({**body, "expected_updated_at": STAMP})

    assert {item["loc"][0] for item in error.value.errors()} == {field}


def test_general_patch_accepts_and_trims() -> None:
    patch = GeneralPatch.model_validate(
        {
            "name": "  Örebro Förening  ",
            "time_zone": "Europe/Helsinki",
            "currency": "EUR",
            "expected_updated_at": STAMP,
        }
    )

    assert patch.name == "Örebro Förening"
    assert patch.time_zone == "Europe/Helsinki"


def test_general_patch_needs_the_concurrency_token() -> None:
    with pytest.raises(ValidationError):
        GeneralPatch.model_validate({"name": "Utan token"})
