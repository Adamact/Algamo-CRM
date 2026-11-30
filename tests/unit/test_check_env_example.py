import importlib.util
from pathlib import Path

from crm.core.config import Settings

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "check_env_example", ROOT / "scripts" / "check_env_example.py"
)
assert _spec and _spec.loader
check_env_example = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_env_example)


def test_env_example_matches_settings() -> None:
    assert check_env_example.check(Settings, ROOT / ".env.example") == []


def test_field_added_only_to_settings_fails() -> None:
    class Extended(Settings):
        brand_new_setting: str = "x"

    problems = check_env_example.check(Extended, ROOT / ".env.example")

    assert problems == ["BRAND_NEW_SETTING is in Settings but missing from .env.example"]


def test_key_only_in_example_fails(tmp_path: Path) -> None:
    example = tmp_path / ".env.example"
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    example.write_text(text + "UNKNOWN_SETTING=1\n", encoding="utf-8")

    problems = check_env_example.check(Settings, example)

    assert problems == ["UNKNOWN_SETTING is in .env.example but not a field of Settings"]
