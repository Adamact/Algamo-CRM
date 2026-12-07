"""The shared import fixtures (#52): reproducible from their generator, with the quirks
tests/fixtures/import/README.md promises, and cheap for the guard to scan."""

import csv
import importlib.util
import io
import re
import time
import unicodedata
import zipfile
from datetime import date, timedelta
from pathlib import Path
from types import ModuleType
from xml.etree import ElementTree as ET

import pytest

from guardrails import spreadsheet_fixtures
from guardrails.core import Repo

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "import"
GENERATOR = ROOT / "scripts" / "fixtures" / "build_import_fixtures.py"
MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def _generator() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_import_fixtures", GENERATOR)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _xml(workbook: str, part: str) -> str:
    with zipfile.ZipFile(FIXTURES / workbook) as archive:
        return archive.read(part).decode("utf-8")


def _cell(sheet_xml: str, ref: str) -> str:
    match = re.search(rf'<c r="{ref}"[^>]*>(.*?)</c>', sheet_xml)
    assert match is not None, ref
    return match.group(1)


def test_the_generator_reproduces_the_committed_files(tmp_path: Path) -> None:
    written = _generator().build(tmp_path)
    names = sorted(path.name for path in written)
    committed = sorted(p.name for p in FIXTURES.iterdir() if p.suffix in (".csv", ".xlsx"))
    assert names == committed
    for name in names:
        assert (tmp_path / name).read_bytes() == (FIXTURES / name).read_bytes(), name


def test_the_readme_describes_every_fixture() -> None:
    readme = (FIXTURES / "README.md").read_text(encoding="utf-8")
    for path in FIXTURES.iterdir():
        if path.suffix in (".csv", ".xlsx"):
            assert f"`{path.name}`" in readme, path.name


def test_the_swedish_excel_save_is_windows_1252_with_a_separator_hint() -> None:
    data = (FIXTURES / "kunder_semikolon_win1252.csv").read_bytes()
    with pytest.raises(UnicodeDecodeError):
        data.decode("utf-8")
    text = data.decode("cp1252")
    assert text.startswith("sep=;\r\n")
    assert "Örebro" in text
    assert "12" + chr(0xA0) + "500:-" in text


def test_the_contacts_file_has_a_bom_and_a_decomposed_name() -> None:
    data = (FIXTURES / "kontakter_utf8_bom.csv").read_bytes()
    assert data.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
    names = [row[0] + " " + row[1] for row in rows[1:]]
    decomposed = [name for name in names if not unicodedata.is_normalized("NFC", name)]
    assert decomposed == [unicodedata.normalize("NFD", "Björn Nyström")]
    companies = (FIXTURES / "kunder_semikolon_win1252.csv").read_bytes().decode("cp1252")
    assert all(row[4] in companies for row in rows[1:])


def test_exports_have_their_providers_headers() -> None:
    outlook = (FIXTURES / "outlook_kontakter_export.csv").read_bytes().decode("cp1252")
    header = next(csv.reader(io.StringIO(outlook)))
    for column in (
        "Förnamn",
        "Efternamn",
        "E-postadress",
        "Företag",
        "Befattning",
        "Telefon (arbete)",
        "Mobiltelefon",
    ):
        assert column in header
    assert outlook.startswith('"Förnamn","Mellannamn"')
    google = (FIXTURES / "google_contacts_export.csv").read_text(encoding="utf-8")
    header = next(csv.reader(io.StringIO(google)))
    for column in ("First Name", "Last Name", "E-mail 1 - Value", "Organization Name"):
        assert column in header


def test_the_empty_file_has_headers_only() -> None:
    rows = list(csv.reader(io.StringIO((FIXTURES / "tom.csv").read_text(encoding="utf-8"))))
    assert len(rows) == 1 and rows[0][0] == "Företag"


def test_the_sponsor_workbook_has_every_quirk() -> None:
    workbook = _xml("sponsorer_partnerorg.xlsx", "xl/workbook.xml")
    sheets = [
        (sheet.get("name"), sheet.get("state"))
        for sheet in ET.fromstring(workbook).iter(f"{MAIN}sheet")  # noqa: S314 - our fixture
    ]
    assert sheets == [("Sponsorer 2025", None), ("Kontakter", None), ("Nivåer", "hidden")]
    assert 'date1904="1"' not in workbook

    sheet = _xml("sponsorer_partnerorg.xlsx", "xl/worksheets/sheet1.xml")
    assert '<row r="1"' not in sheet  # the first row is empty
    assert re.findall(r'<mergeCell ref="([^"]+)"/>', sheet) == ["A2:K2", "A3:D3", "E3:H3", "I3:K3"]
    # A formula with the value Excel cached for it.
    assert _cell(sheet, "G5") == "<f>F5*12</f><v>30000</v>"
    # A 1900-system serial date: 45730 is 14 March 2025.
    serial = int(re.sub(r"\D", "", _cell(sheet, "H5")))
    assert date(1899, 12, 30) + timedelta(days=serial) == date(2025, 3, 14)
    # Numbers that lost their space or leading zero, and a 12-digit number.
    assert _cell(sheet, "C5") == "<v>70210</v>"
    assert re.fullmatch(r"<v>7\d{8}</v>", _cell(sheet, "J5"))
    assert re.fullmatch(r"<v>16\d{10}</v>", _cell(sheet, "B5"))
    styles = _xml("sponsorer_partnerorg.xlsx", "xl/styles.xml")
    assert 'formatCode="0.00E+00"' in styles


def test_the_mac_workbook_uses_the_1904_date_system() -> None:
    assert 'date1904="1"' in _xml("mac_1904.xlsx", "xl/workbook.xml")
    sheet = _xml("mac_1904.xlsx", "xl/worksheets/sheet1.xml")
    serial = int(re.sub(r"\D", "", _cell(sheet, "C2")))
    assert date(1904, 1, 1) + timedelta(days=serial) == date(2025, 3, 14)


def test_the_broken_file_is_broken_in_the_promised_ways() -> None:
    rows = list(csv.reader(io.StringIO((FIXTURES / "trasig.csv").read_text(encoding="utf-8"))))
    widths = {len(row) for row in rows}
    assert {0, 1, 4, 5, 7} <= widths  # empty, short, ragged and long rows
    emails = [row[2] for row in rows[1:] if len(row) > 2]
    assert not any(re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]+", email) for email in emails)


def test_the_guard_scans_the_fixture_set_quickly() -> None:
    files = {
        f"tests/fixtures/import/{path.name}": path.read_bytes()
        for path in FIXTURES.iterdir()
        if path.suffix in (".csv", ".xlsx")
    }
    repo = Repo.from_mapping(files)
    started = time.perf_counter()
    findings = spreadsheet_fixtures.check(repo)
    elapsed = time.perf_counter() - started
    assert findings == []
    assert elapsed < 1.0, elapsed


@pytest.mark.parametrize("workbook", ["sponsorer_partnerorg.xlsx", "mac_1904.xlsx"])
def test_workbooks_are_the_same_on_every_platform(workbook: str) -> None:
    # Stored parts with fixed metadata and LF only: no zlib build or Windows line ending
    # changes the bytes, so CI regenerates exactly what a developer committed.
    with zipfile.ZipFile(FIXTURES / workbook) as archive:
        for info in archive.infolist():
            assert info.compress_type == zipfile.ZIP_STORED, info.filename
            assert (info.create_system, info.date_time) == (0, (1980, 1, 1, 0, 0, 0))
            assert b"\r" not in archive.read(info), info.filename
