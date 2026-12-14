"""One serializer for exported cells (#64): what a list cell shows, as a typed value.

The view export mirrors the record table's cells (`frontend/src/components/record-table/
cells.tsx`) over the rows the entity's API presents, so an export holds what the user
sees, with types a spreadsheet understands:

- select: the option's label (the client sends the labels it shows, in the UI language);
- relations and members: the display name; tags and lists: `, `-separated;
- dates: real dates (`YYYY-MM-DD` in CSV); amounts: a number in kronor plus a separate
  currency column; probability: the number;
- phones: display format (`+46 70 123 45 67`); org.nr: `556677-8899`.

Text cells are escaped against spreadsheet formulas in CSV (`crm.common.csv_safe`); in
xlsx they are plain string cells. Numbers are never escaped: `-500` stays numeric.
"""

import csv
import io
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from crm.common.csv_safe import BOM, safe_cell
from crm.entities.registry import FieldSpec

Format = Literal["xlsx", "csv_excel", "csv_utf8"]
FORMATS: tuple[Format, ...] = ("xlsx", "csv_excel", "csv_utf8")
Cell = str | int | Decimal | date | None

# The relation field's object in the presented row (cells.tsx RELATION_OBJECTS, kept
# equal by a test). A relation column without an entry exports empty.
RELATION_OBJECTS = {
    "company_id": "company",
    "primary_contact_id": "primary_contact",
    "deal_id": "deal",
    "sponsorship_package_id": "sponsorship_package",
}


@dataclass(frozen=True)
class Labels:
    """Display words the client sends in the user's UI language."""

    yes: str = "Ja"
    no: str = "Nej"
    currency: str = "valuta"
    # "{name}" is replaced: a linked record in the Papperskorg.
    deleted: str = "{name} (borttagen)"


@dataclass(frozen=True)
class Column:
    name: str
    header: str
    spec: FieldSpec
    # Select values → the labels the table shows.
    options: Mapping[str, str] = field(default_factory=dict)

    @property
    def is_money(self) -> bool:
        return self.spec.type == "money_minor"


def headers(columns: Sequence[Column], labels: Labels) -> list[str]:
    """The header row: an amount column is followed by its currency column."""
    out: list[str] = []
    for column in columns:
        out.append(column.header)
        if column.is_money:
            out.append(f"{column.header} ({labels.currency})")
    return out


def _as_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and len(value) >= 10:
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def _number(value: Any) -> int | Decimal | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, Decimal):
        return value
    return None


def _major(minor: Any) -> Decimal | None:
    """Öre → kronor: 1250050 → 12500.5."""
    if isinstance(minor, bool) or not isinstance(minor, int | Decimal):
        return None
    return (Decimal(minor) / 100).normalize() if minor % 100 else Decimal(minor // 100)


def _linked(value: Any, labels: Labels) -> str:
    if not isinstance(value, Mapping) or not value.get("name"):
        return ""
    name = str(value["name"])
    return labels.deleted.replace("{name}", name) if value.get("deleted") else name


def _joined(values: Iterable[Any]) -> str:
    return ", ".join(str(v) for v in values if v is not None and v != "")


def cells(row: Mapping[str, Any], column: Column, labels: Labels) -> list[Cell]:
    """The cell (two for an amount: the number and the currency) of `column` in `row`."""
    name, spec = column.name, column.spec
    value = row.get(name)
    if column.is_money:
        minor = value
        return [_major(minor), (row.get("currency") or "SEK") if minor is not None else None]
    if name in ("name", "full_name"):
        return [str(row.get("display_name") or row.get("name") or "")]
    if name == "do_not_contact":
        return [labels.yes if row.get("do_not_contact") is True else ""]
    if name == "org_number":
        return [row.get("org_number_formatted") or ""]
    if name in ("phone", "mobile_phone"):
        return [row.get(f"{name}_display") or value or ""]
    if name == "primary_email":
        emails = row.get("emails") or []
        primary = next((e.get("email") for e in emails if e.get("is_primary")), None)
        return [primary or ""]
    if name == "stage_id":
        stage = row.get("stage") or {}
        return [stage.get("name") or "" if isinstance(stage, Mapping) else ""]
    if name == "pipeline_id":
        return [row.get("pipeline_name") or ""]
    if name == "probability":
        return [_number(row.get("effective_probability"))]
    if spec.custom_key and spec.type == "user":
        return [row.get(f"{name}_display") or ""]
    if spec.type == "select":
        if value is None or value == "":
            return [""]
        if isinstance(value, list):
            return [_joined(column.options.get(str(v), str(v)) for v in value)]
        return [column.options.get(str(value), str(value))]
    if spec.type == "user":
        owner = row.get("owner")
        return [owner.get("name") or "" if isinstance(owner, Mapping) else ""]
    if spec.type == "relation":
        return [_linked(row.get(RELATION_OBJECTS.get(name, "")), labels)]
    if spec.type == "date":
        return [_as_date(value)]
    if spec.type == "tags":
        return [_joined(tag.get("name") for tag in row.get("tags") or [])]
    if spec.type == "boolean" or isinstance(value, bool):
        return [labels.yes if value is True else labels.no if value is False else ""]
    if isinstance(value, list):
        return [_joined(value)]
    number = _number(value)
    if number is not None:
        return [number]
    if value is None:
        return [""]
    if isinstance(value, Mapping):
        return [str(value.get("name") or "")]
    return [str(value)]


def row_cells(row: Mapping[str, Any], columns: Sequence[Column], labels: Labels) -> list[Cell]:
    out: list[Cell] = []
    for column in columns:
        out += cells(row, column, labels)
    return out


def _number_text(value: int | Decimal, decimal_comma: bool) -> str:
    text = format(value, "f") if isinstance(value, Decimal) else str(value)
    return text.replace(".", ",") if decimal_comma else text


def csv_text(value: Cell, *, decimal_comma: bool) -> str:
    """A cell as CSV text: numbers as numbers (never escaped), dates ISO, text escaped."""
    if value is None:
        return ""
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, int | Decimal) and not isinstance(value, bool):
        return _number_text(value, decimal_comma)
    return safe_cell(value)


def csv_lines(header: Sequence[str], rows: Iterable[Sequence[Cell]], fmt: Format) -> Iterator[str]:
    """CSV for Excel (semicolon, BOM, decimal comma) or plain UTF-8 CSV (comma, point)."""
    excel = fmt == "csv_excel"
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";" if excel else ",", lineterminator="\r\n")

    def line(texts: Sequence[str]) -> str:
        writer.writerow(texts)
        text = buffer.getvalue()
        buffer.seek(0)
        buffer.truncate()
        return text

    yield (BOM if excel else "") + line([safe_cell(h) for h in header])
    for row in rows:
        yield line([csv_text(cell, decimal_comma=excel) for cell in row])
