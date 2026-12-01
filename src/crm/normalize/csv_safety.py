"""Spreadsheet-injection helpers (#53). `escape_csv_cell` is the export guard from
crm.common.csv_safe (#27), re-exported so there is one rule; `unescape_csv_cell` strips
exactly that prefix on import, so files the CRM exported re-import losslessly."""

from crm.common.csv_safe import safe_cell

_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def escape_csv_cell(value: object) -> str:
    """Text starting with `=`, `+`, `-`, `@`, a tab or a CR gets a `'` prefix (OWASP)."""
    return safe_cell(value)


def unescape_csv_cell(value: str) -> str:
    if len(value) >= 2 and value[0] == "'" and value[1:].startswith(_FORMULA_START):
        return value[1:]
    return value
