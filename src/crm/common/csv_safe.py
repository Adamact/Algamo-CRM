"""CSV for Swedish Excel, safe against formula injection (#27; reused by the record export).

- UTF-8 with a BOM and `;` as separator: Excel with a Swedish locale opens å/ä/ö and the
  columns correctly on a double click.
- A cell that starts with `=`, `+`, `-`, `@`, a tab or a carriage return is prefixed with
  `'`, so a value like `=HYPERLINK(...)` is shown as text instead of being evaluated.
- A cell that already starts with `'` before such a character gets one more `'`. Otherwise
  the text `'@anna` would be indistinguishable from an escaped `@anna` and lose its
  apostrophe on re-import (crm.normalize.csv_safety strips exactly one).
"""

import csv
import io
from collections.abc import Iterable, Iterator
from typing import Any

BOM = "﻿"
DELIMITER = ";"
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def safe_cell(value: Any) -> str:
    """One cell as text: None is empty, formula-like text is neutralized."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    text = str(value)
    if is_formula_like(text):
        return "'" + text
    return text


def is_formula_like(text: str) -> bool:
    """Formula-like text, also behind any number of leading apostrophes."""
    return text.lstrip("'").startswith(_FORMULA_START)


def csv_lines(header: Iterable[str], rows: Iterable[Iterable[Any]]) -> Iterator[str]:
    """The BOM plus header, then one CSV line per row (with its line break), for streaming."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=DELIMITER, lineterminator="\r\n")

    def line(cells: Iterable[Any]) -> str:
        writer.writerow([safe_cell(cell) for cell in cells])
        text = buffer.getvalue()
        buffer.seek(0)
        buffer.truncate()
        return text

    yield BOM + line(header)
    for row in rows:
        yield line(row)
