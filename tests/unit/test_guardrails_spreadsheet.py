"""The spreadsheet rule (scripts/guardrails/spreadsheet_fixtures.py): R2 inside workbooks.

Lives next to test_guardrails.py rather than in tests/unit/guardrails/, because a test
package called `guardrails` would shadow the package under scripts/.
Offending values are built at runtime, so this file passes the text rules itself.
"""

import io
import string
import zipfile
from pathlib import Path

from guardrails import run
from guardrails.core import Finding, Repo
from guardrails.r2_data import luhn_valid

REAL_EMAIL = "anna@" + "gmail.com"
FIXTURE = "tests/fixtures/import/sponsorer.xlsx"

_NS = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
_RNS = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'


def _valid_personnummer(yymmdd: str, three: str) -> str:
    """A ten-digit number with a plausible date and a valid check digit."""
    check = next(d for d in string.digits if luhn_valid(yymmdd + three + d))
    return yymmdd + three + check


PNR = _valid_personnummer("850412", "238")


def workbook(cells: dict[str, str], *, shared: bool = False, sheet: str = "Kontakter") -> bytes:
    """A minimal .xlsx with one sheet; `cells` maps a reference to its text."""
    strings = list(cells.values())
    rows = "".join(
        f'<c r="{ref}" t="s"><v>{strings.index(text)}</v></c>'
        if shared
        else f'<c r="{ref}" t="inlineStr"><is><t>{text}</t></is></c>'
        for ref, text in cells.items()
    )
    parts = {
        "xl/workbook.xml": f"<workbook {_NS} {_RNS}><sheets>"
        f'<sheet name="{sheet}" sheetId="1" state="hidden" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/'
        'package/2006/relationships"><Relationship Id="rId1" Type="t" '
        'Target="worksheets/sheet1.xml"/></Relationships>',
        "xl/worksheets/sheet1.xml": f"<worksheet {_NS}><sheetData><row>{rows}</row>"
        "</sheetData></worksheet>",
    }
    if shared:
        items = "".join(f"<si><t>{text}</t></si>" for text in strings)
        parts["xl/sharedStrings.xml"] = f"<sst {_NS}>{items}</sst>"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, xml in parts.items():
            archive.writestr(name, xml)
    return buffer.getvalue()


def scan(files: dict[str, str | bytes | None]) -> list[Finding]:
    return run(Repo.from_mapping(files))


def test_real_email_in_a_cell_fails_without_printing_the_address() -> None:
    for shared in (False, True):
        findings = scan({FIXTURE: workbook({"A1": "Namn", "B7": REAL_EMAIL}, shared=shared)})
        assert [f.rule for f in findings] == ["r2-email"]
        rendered = findings[0].render()
        assert FIXTURE in rendered
        assert 'sheet "Kontakter" cell B7' in rendered
        assert REAL_EMAIL not in rendered
        assert "gmail" not in rendered


def test_reserved_domain_in_a_cell_passes() -> None:
    assert scan({FIXTURE: workbook({"B7": "anna@example.com"})}) == []


def test_valid_personnummer_in_a_cell_fails_without_printing_it() -> None:
    findings = scan({FIXTURE: workbook({"C3": f"{PNR[:6]}-{PNR[6:]}"})})
    assert [f.rule for f in findings] == ["r2-personnummer"]
    assert "cell C3" in findings[0].render()
    assert PNR[6:] not in findings[0].render()


def test_personnummer_stored_as_a_number_is_found() -> None:
    sheet = (
        f'<worksheet {_NS}><sheetData><row><c r="D2"><v>1.9{PNR}E11</v></c></row>'
        "</sheetData></worksheet>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("xl/worksheets/sheet1.xml", sheet)
    findings = scan({FIXTURE: buffer.getvalue()})
    assert [f.rule for f in findings] == ["r2-personnummer"]
    assert "cell D2" in findings[0].render()


def test_organisation_number_in_a_cell_passes() -> None:
    assert scan({FIXTURE: workbook({"B2": "402301-2345", "B3": "16" + "4023012345"})}) == []


def test_fixtures_get_no_personnummer_exception() -> None:
    # No allowlist: a valid personnummer fails in fixtures as everywhere else.
    text = f"Personnummer {PNR[:6]}-{PNR[6:]}\n"
    utf8 = scan({"tests/fixtures/import/trasig.csv": text})
    cp1252 = scan({"tests/fixtures/import/trasig.csv": ("Åsa;" + text).encode("cp1252")})
    assert [f.rule for f in utf8] == [f.rule for f in cp1252] == ["r2-personnummer"]


def test_samordningsnummer_in_a_cell_fails() -> None:
    # Day + 60: the 12th becomes 72.
    number = _valid_personnummer("850472", "238")
    assert [f.rule for f in scan({FIXTURE: workbook({"A1": number})})] == ["r2-personnummer"]


def test_document_properties_are_checked() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("docProps/core.xml", f"<p><creator>{REAL_EMAIL}</creator></p>")
    findings = scan({FIXTURE: buffer.getvalue()})
    assert [f.rule for f in findings] == ["r2-email"]
    assert "part docProps/core.xml" in findings[0].render()


def test_windows_1252_csv_is_checked() -> None:
    line = f"Åsa Öberg;{REAL_EMAIL}\r\n".encode("cp1252")
    findings = scan({"tests/fixtures/import/kunder.csv": b"sep=;\r\n" + line})
    assert [f.rule for f in findings] == ["r2-email"]
    assert "line 2" in findings[0].render()


def test_unreadable_workbook_fails() -> None:
    assert [f.rule for f in scan({FIXTURE: b"not a zip"})] == ["r2-spreadsheet"]


SAMPLES = Path(__file__).resolve().parents[2] / "scripts" / "guardrails" / "samples"


def test_failing_sample_workbook_fails_and_passing_one_passes() -> None:
    fail = (SAMPLES / "r2_spreadsheet.fail.xlsx.sample").read_bytes()
    passing = (SAMPLES / "r2_spreadsheet.pass.xlsx.sample").read_bytes()
    findings = scan({FIXTURE: fail})
    assert [f.rule for f in findings] == ["r2-email"]
    assert 'sheet "Kontakter" cell A2' in findings[0].render()
    assert "gmail" not in findings[0].render()
    assert scan({FIXTURE: passing}) == []
