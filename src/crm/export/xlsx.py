"""A minimal Excel (.xlsx) writer: one sheet, typed cells, built in memory (#64).

Enough for an export and no dependency: text is always an inline string cell (never a
formula, so `=HYPERLINK(...)` stays inert text and gets no `'` prefix), numbers are
numbers, dates are real date cells (`YYYY-MM-DD`). The header row is bold and frozen.

    data = write_xlsx("Företag", ["Namn", "Belopp"], [["Exempel AB", Decimal("12.5")]])
"""

import io
import re
import zipfile
from collections.abc import Iterable, Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from xml.sax.saxutils import escape

# Characters XML 1.0 does not allow (a spreadsheet may hold them; Excel would refuse).
_ILLEGAL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")
_EPOCH = date(1899, 12, 30)
MAX_SHEET_NAME = 31

_DECLARATION = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
_OOXML = "http://schemas.openxmlformats.org"
_PKG = f"{_OOXML}/package/2006"
_DOC = f"{_OOXML}/officeDocument/2006/relationships"
_SPREADSHEET = "application/vnd.openxmlformats-officedocument.spreadsheetml"
_MAIN = f"{_OOXML}/spreadsheetml/2006/main"

_CONTENT_TYPES = "".join(
    [
        _DECLARATION,
        f'<Types xmlns="{_PKG}/content-types">',
        '<Default Extension="rels"',
        ' ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
        '<Default Extension="xml" ContentType="application/xml"/>',
        f'<Override PartName="/xl/workbook.xml" ContentType="{_SPREADSHEET}.sheet.main+xml"/>',
        '<Override PartName="/xl/worksheets/sheet1.xml"',
        f' ContentType="{_SPREADSHEET}.worksheet+xml"/>',
        f'<Override PartName="/xl/styles.xml" ContentType="{_SPREADSHEET}.styles+xml"/>',
        "</Types>",
    ]
)

_ROOT_RELS = "".join(
    [
        _DECLARATION,
        f'<Relationships xmlns="{_PKG}/relationships">',
        f'<Relationship Id="rId1" Type="{_DOC}/officeDocument" Target="xl/workbook.xml"/>',
        "</Relationships>",
    ]
)

_WORKBOOK_RELS = "".join(
    [
        _DECLARATION,
        f'<Relationships xmlns="{_PKG}/relationships">',
        f'<Relationship Id="rId1" Type="{_DOC}/worksheet" Target="worksheets/sheet1.xml"/>',
        f'<Relationship Id="rId2" Type="{_DOC}/styles" Target="styles.xml"/>',
        "</Relationships>",
    ]
)

# Style 0: default; 1: date (YYYY-MM-DD); 2: bold header.
_FONT = '<sz val="11"/><name val="Calibri"/>'
_XF = 'fillId="0" borderId="0" xfId="0"'
_STYLES = "".join(
    [
        _DECLARATION,
        f'<styleSheet xmlns="{_MAIN}">',
        '<numFmts count="1"><numFmt numFmtId="164" formatCode="yyyy-mm-dd"/></numFmts>',
        f'<fonts count="2"><font>{_FONT}</font><font><b/>{_FONT}</font></fonts>',
        '<fills count="2"><fill><patternFill patternType="none"/></fill>',
        '<fill><patternFill patternType="gray125"/></fill></fills>',
        '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>',
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/>',
        "</cellStyleXfs>",
        '<cellXfs count="3">',
        f'<xf numFmtId="0" fontId="0" {_XF}/>',
        f'<xf numFmtId="164" fontId="0" {_XF} applyNumberFormat="1"/>',
        f'<xf numFmtId="0" fontId="1" {_XF} applyFont="1"/>',
        "</cellXfs></styleSheet>",
    ]
)


def _workbook(sheet_name: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
        ' xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f'<sheets><sheet name="{escape(sheet_name, {chr(34): "&quot;"})}" sheetId="1" r:id="rId1"/>'
        "</sheets></workbook>"
    )


def sheet_name(title: str) -> str:
    """A valid sheet name: at most 31 characters, none of `[]:*?/\\`."""
    cleaned = re.sub(r"[\[\]:*?/\\]", " ", title).strip() or "Export"
    return cleaned[:MAX_SHEET_NAME]


def column_letter(index: int) -> str:
    """0 → A, 25 → Z, 26 → AA."""
    letters = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


def _text(value: str) -> str:
    return escape(_ILLEGAL.sub("", value))


def cell_xml(ref: str, value: Any, *, header: bool = False) -> str:
    """One `<c>`: a number, a date or an inline string; None is no cell at all."""
    if value is None or value == "":
        return ""
    if isinstance(value, bool):
        value = "true" if value else "false"
    if isinstance(value, datetime):
        value = value.date()
    if isinstance(value, date):
        serial = (value - _EPOCH).days
        return f'<c r="{ref}" s="1"><v>{serial}</v></c>'
    if isinstance(value, int | float | Decimal) and not header:
        return f'<c r="{ref}"><v>{value}</v></c>'
    text = _text(str(value))
    space = ' xml:space="preserve"' if text != text.strip() else ""
    style = ' s="2"' if header else ""
    return f'<c r="{ref}" t="inlineStr"{style}><is><t{space}>{text}</t></is></c>'


def _row_xml(number: int, cells: Sequence[Any], *, header: bool = False) -> str:
    inner = "".join(
        cell_xml(f"{column_letter(i)}{number}", value, header=header)
        for i, value in enumerate(cells)
    )
    return f'<row r="{number}">{inner}</row>'


def write_xlsx(
    title: str, header: Sequence[str], rows: Iterable[Sequence[Any]], *, widths: Sequence[int] = ()
) -> bytes:
    """The workbook's bytes; rows are written one by one into the compressed sheet."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", _CONTENT_TYPES)
        archive.writestr("_rels/.rels", _ROOT_RELS)
        archive.writestr("xl/workbook.xml", _workbook(sheet_name(title)))
        archive.writestr("xl/_rels/workbook.xml.rels", _WORKBOOK_RELS)
        archive.writestr("xl/styles.xml", _STYLES)
        with archive.open("xl/worksheets/sheet1.xml", "w") as sheet:
            cols = "".join(
                f'<col min="{i + 1}" max="{i + 1}" width="{w}" customWidth="1"/>'
                for i, w in enumerate(widths)
            )
            sheet.write(
                (
                    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                    '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                    '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2"'
                    ' activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
                    + (f"<cols>{cols}</cols>" if cols else "")
                    + "<sheetData>"
                    + _row_xml(1, header, header=True)
                ).encode()
            )
            for number, row in enumerate(rows, start=2):
                sheet.write(_row_xml(number, row).encode())
            sheet.write(b"</sheetData></worksheet>")
    return buffer.getvalue()
