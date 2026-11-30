from check_env_documented import DOC, missing_settings
from crm.core.config import Settings


def test_every_setting_is_documented() -> None:
    assert missing_settings(Settings.model_fields, DOC.read_text(encoding="utf-8")) == []


def test_an_undocumented_setting_fails() -> None:
    fields = [*Settings.model_fields, "new_secret"]
    assert missing_settings(fields, DOC.read_text(encoding="utf-8")) == ["NEW_SECRET"]


def test_only_backticked_names_count() -> None:
    assert missing_settings(["new_secret"], "We will add NEW_SECRET later.") == ["NEW_SECRET"]
    assert missing_settings(["new_secret"], "| `NEW_SECRET` | ... |") == []
