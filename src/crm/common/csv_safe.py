"""CSV for Swedish Excel, safe against formula injection (#27; reused by the record export).

- UTF-8 with a BOM and `;` as separator: Excel with a Swedish locale opens å/ä/ö and the
  columns correctly on a double click.
- A cell that starts with `=`, `+`, `-`, `@`, a tab or a carriage return is prefixed with
  `'`, so a value like `=HYPERLINK(...)` is shown as text instead of being evaluated.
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
    if text.startswith(_FORMULA_START):
        return "'" + text
    return text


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
