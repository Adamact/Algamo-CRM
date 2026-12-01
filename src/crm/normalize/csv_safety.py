"""Spreadsheet-injection helpers (#53). `escape_csv_cell` is the export guard from
crm.common.csv_safe (#27), re-exported so there is one rule; `unescape_csv_cell` strips
exactly that prefix on import, so files the CRM exported re-import losslessly."""

from crm.common.csv_safe import is_formula_like, safe_cell


def escape_csv_cell(value: object) -> str:
    """Text starting with `=`, `+`, `-`, `@`, a tab or a CR gets a `'` prefix (OWASP),
    also when apostrophes come first, so the prefix can always be told from the text."""
    return safe_cell(value)


def unescape_csv_cell(value: str) -> str:
    """Removes the one `'` that `escape_csv_cell` added."""
    if value.startswith("'") and is_formula_like(value):
        return value[1:]
    return value
