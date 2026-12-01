"""Yes/no cells (#53): Ja/Nej, J/N, X/blank, 1/0, true/false, yes/no."""

from crm.normalize.result import NormalizeResult, error
from crm.normalize.text import clean

TRUE_WORDS = frozenset({"ja", "j", "x", "1", "true", "yes", "y", "sant"})
FALSE_WORDS = frozenset({"nej", "n", "0", "false", "no", "falskt", ""})


def normalize_boolean(value: str | int | bool | None) -> NormalizeResult[bool]:
    if isinstance(value, bool):
        return NormalizeResult(value)
    text = "" if value is None else clean(str(value)).lower()
    if text in TRUE_WORDS:
        return NormalizeResult(True)
    if text in FALSE_WORDS:
        return NormalizeResult(False)
    return error("invalid_boolean")
