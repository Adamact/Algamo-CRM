"""Text (#53), applied first to every string: Unicode NFC (macOS files store å/ä/ö
decomposed), zero-width and control characters removed, whitespace trimmed and collapsed,
maximum lengths per kind."""

import re
import unicodedata
from typing import Literal

from crm.normalize.result import NormalizeResult, error

Kind = Literal["name", "title", "note", "text"]
MAX_LENGTH: dict[str, int] = {"name": 200, "title": 200, "note": 10_000, "text": 10_000}

_ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff"), None)
_SPACES = re.compile("[\\s\u00a0\u202f\u2007]+")
_LINE_SPACES = re.compile(r"[^\S\n]+")


def clean(value: str, *, keep_newlines: bool = False) -> str:
    text = unicodedata.normalize("NFC", value).translate(_ZERO_WIDTH)
    text = "".join(
        ch
        for ch in text
        if ch in "\n\t" or unicodedata.category(ch) not in ("Cc", "Cf", "Cs", "Co")
    )
    if keep_newlines:
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        lines = [_LINE_SPACES.sub(" ", line).strip() for line in text.split("\n")]
        return "\n".join(lines).strip()
    return _SPACES.sub(" ", text).strip()


def normalize_text(value: str | None, kind: Kind = "text") -> NormalizeResult[str]:
    if value is None:
        return NormalizeResult(None)
    text = clean(str(value), keep_newlines=kind == "note")
    if not text:
        return NormalizeResult(None)
    limit = MAX_LENGTH[kind]
    if len(text) > limit:
        return error("too_long", text, max=limit)
    return NormalizeResult(text)
