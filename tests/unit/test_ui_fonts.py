"""The font keys of Inställningar → Utseende are one list in four places: the API, the
database CHECK, the CSS that draws them and the frontend's options."""

import re
from pathlib import Path

from crm.auth.preferences import DEFAULT_UI_FONT, UI_FONTS

ROOT = Path(__file__).resolve().parents[2]


def test_the_check_constraint_lists_exactly_the_api_keys() -> None:
    sql = (ROOT / "migrations/0064_user_ui_font.sql").read_text(encoding="utf-8")
    [listed] = re.findall(r"ui_font in \(([^)]*)\)", sql)

    assert tuple(re.findall(r"'([^']+)'", listed)) == UI_FONTS
    assert f"default '{DEFAULT_UI_FONT}'" in sql


def test_every_key_but_the_default_has_css_and_every_key_a_stack() -> None:
    css = (ROOT / "frontend/src/styles/tokens.css").read_text(encoding="utf-8")

    overrides = set(re.findall(r":root\[data-font='([a-z]+)'\]", css))
    stacks = set(re.findall(r"--font-stack-([a-z]+):", css))
    assert overrides == set(UI_FONTS) - {DEFAULT_UI_FONT}
    assert stacks == set(UI_FONTS)


def test_the_frontend_offers_the_same_keys_in_the_same_order() -> None:
    source = (ROOT / "frontend/src/lib/uiFont.ts").read_text(encoding="utf-8")
    [listed] = re.findall(r"UI_FONTS = \[([^\]]*)\]", source)

    assert tuple(re.findall(r"'([^']+)'", listed)) == UI_FONTS
