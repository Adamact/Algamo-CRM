"""The shared CSV writer (#27): Swedish Excel friendly and safe against formula injection."""

import csv
import io

import pytest

from crm.common.csv_safe import BOM, csv_lines, safe_cell


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ('=HYPERLINK("https://example.com")', '\'=HYPERLINK("https://example.com")'),
        ("+46 70 123", "'+46 70 123"),
        ("-1", "'-1"),
        ("@SUM(A1)", "'@SUM(A1)"),
        ("\tTabb", "'\tTabb"),
        ("\rRetur", "'\rRetur"),
        ("Åsa Ödmark", "Åsa Ödmark"),
        ("a=b", "a=b"),
        (None, ""),
        (42, "42"),
        (True, "true"),
    ],
)
def test_safe_cell(value: object, expected: str) -> None:
    assert safe_cell(value) == expected


def test_csv_lines_start_with_a_bom_and_use_semicolons() -> None:
    text = "".join(csv_lines(["namn", "ort"], [["Åsa; Ödmark", "Älvsbyn"], ["=1+1", None]]))
    assert text.startswith(BOM)
    rows = list(csv.reader(io.StringIO(text.removeprefix(BOM)), delimiter=";"))
    assert rows == [["namn", "ort"], ["Åsa; Ödmark", "Älvsbyn"], ["'=1+1", ""]]
    assert text.endswith("\r\n")


def test_csv_lines_stream_one_line_at_a_time() -> None:
    lines = list(csv_lines(["a"], [["1"], ["2"]]))
    assert lines == [BOM + "a\r\n", "1\r\n", "2\r\n"]
