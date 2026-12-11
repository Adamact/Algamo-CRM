"""The export serializer (#64): cells as the table shows them, typed, and injection-safe."""

import csv
import io
import zipfile
from datetime import date
from decimal import Decimal
from xml.etree import ElementTree as ET

import pytest

from crm.entities.registry import FieldSpec
from crm.export import registry
from crm.export.backup import backup_text
from crm.export.registry import DENY, BackupRegistryError, register_backup_exporter
from crm.export.serialize import Column, Labels, csv_lines, headers, row_cells
from crm.export.view_export import filename, slug
from crm.export.xlsx import column_letter, sheet_name, write_xlsx

LABELS = Labels()
NS = {"x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def column(name: str, type_: str, **extra: object) -> Column:
    options: dict[str, str] = extra.pop("options", {})  # type: ignore[assignment]
    if type_ == "select":
        extra["options"] = tuple(options) or ("x",)
    spec = FieldSpec(label_key=f"f.{name}", type=type_, **extra)  # type: ignore[arg-type]
    return Column(name, name, spec, options)


ROW = {
    "id": "c1",
    "name": '=HYPERLINK("http://x")',
    "org_number": "5566778899",
    "org_number_formatted": "556677-8899",
    "phone": "+46701740605",
    "phone_display": "070-174 06 05",
    "status": "customer",
    "owner": {"id": "u1", "name": "Anna Berg"},
    "company": {"name": "Exempel AB", "deleted": True},
    "amount_minor": 1250050,
    "currency": "EUR",
    "expected_close_date": "2026-11-30",
    "created_at": "2026-12-01T08:30:00+00:00",
    "tags": [{"id": "t1", "name": "Mässa"}, {"id": "t2", "name": "VIP"}],
    "emails": [
        {"email": "anna@example.com", "is_primary": False},
        {"email": "info@example.com", "is_primary": True},
    ],
    "cf_niva": "guld",
    "cf_antal": -500,
    "cf_aktiv": True,
    "cf_ansvarig": "u2",
    "cf_ansvarig_display": "Erik Lund",
    "stage": {"name": "Offert skickad"},
    "effective_probability": 40,
}

COLUMNS = [
    column("name", "text"),
    column("org_number", "text"),
    column("phone", "text"),
    column("status", "select", options={"customer": "Kund"}),
    column("owner_user_id", "user"),
    column("company_id", "relation", relation_to="company"),
    column("amount_minor", "money_minor"),
    column("expected_close_date", "date"),
    column("created_at", "date"),
    column("tags", "tags"),
    column("primary_email", "text"),
    column("cf_niva", "select", custom_key="niva", options={"guld": "Guld"}),
    column("cf_antal", "text", custom_key="antal"),
    column("cf_aktiv", "boolean", custom_key="aktiv"),
    column("cf_ansvarig", "user", custom_key="ansvarig"),
    column("stage_id", "select"),
    column("probability", "text"),
]


def test_cells_show_what_the_table_shows_with_types() -> None:
    assert headers(COLUMNS, LABELS)[6:8] == ["amount_minor", "amount_minor (valuta)"]
    assert row_cells(ROW, COLUMNS, LABELS) == [
        '=HYPERLINK("http://x")',
        "556677-8899",
        "070-174 06 05",
        "Kund",
        "Anna Berg",
        "Exempel AB (borttagen)",
        Decimal("12500.5"),
        "EUR",
        date(2026, 11, 30),
        date(2026, 12, 1),
        "Mässa, VIP",
        "info@example.com",
        "Guld",
        -500,
        "Ja",
        "Erik Lund",
        "Offert skickad",
        40,
    ]


def test_empty_values_stay_empty() -> None:
    empty = row_cells({"id": "c2"}, COLUMNS, LABELS)
    assert empty[6:8] == [None, None]  # no amount: no currency either
    assert empty[8] is None
    assert all(cell in ("", None) for cell in empty)


@pytest.mark.parametrize("fmt", ["csv_excel", "csv_utf8"])
def test_csv_escapes_text_but_never_numbers(fmt: str) -> None:
    text = "".join(
        csv_lines(
            ["Namn", "Belopp", "Datum"],
            [
                ['=HYPERLINK("http://x")', Decimal("-1234.5"), date(2026, 11, 30)],
                ["-Bindestreck AB", -500, None],
            ],
            fmt,  # type: ignore[arg-type]
        )
    )
    excel = fmt == "csv_excel"
    assert text.startswith("﻿") is excel
    rows = list(csv.reader(io.StringIO(text.lstrip("﻿")), delimiter=";" if excel else ","))
    assert rows[1] == [
        '\'=HYPERLINK("http://x")',
        "-1234,5" if excel else "-1234.5",
        "2026-11-30",
    ]
    assert rows[2] == ["'-Bindestreck AB", "-500", ""]


def _cells(xml: bytes) -> list[ET.Element]:
    return ET.fromstring(xml).findall(".//x:c", NS)  # noqa: S314 - our own test output


def test_xlsx_has_string_cells_numbers_and_real_dates() -> None:
    data = write_xlsx(
        "Företag: Offert/skickad",
        ["Namn", "Belopp", "Datum"],
        [['=HYPERLINK("http://x")', Decimal("-500"), date(2026, 11, 30)], ["Å\x01Ä ", 3, None]],
    )
    archive = zipfile.ZipFile(io.BytesIO(data))
    assert archive.testzip() is None
    workbook = archive.read("xl/workbook.xml").decode()
    assert 'name="Företag  Offert skickad"' in workbook
    cells = _cells(archive.read("xl/worksheets/sheet1.xml"))
    by_ref = {c.get("r"): c for c in cells}
    formula = by_ref["A2"]
    assert formula.get("t") == "inlineStr"
    assert formula.find("x:f", NS) is None  # never a formula cell
    assert formula.findtext(".//x:t", namespaces=NS) == '=HYPERLINK("http://x")'
    assert by_ref["B2"].get("t") is None and by_ref["B2"].findtext("x:v", namespaces=NS) == "-500"
    assert by_ref["C2"].get("s") == "1"
    assert by_ref["C2"].findtext("x:v", namespaces=NS) == str(
        (date(2026, 11, 30) - date(1899, 12, 30)).days
    )
    assert by_ref["A3"].findtext(".//x:t", namespaces=NS) == "ÅÄ "  # control character dropped
    assert "C3" not in by_ref
    assert by_ref["A1"].get("s") == "2"  # bold header


def test_sheet_names_columns_and_file_names() -> None:
    assert [column_letter(i) for i in (0, 25, 26, 701, 702)] == ["A", "Z", "AA", "ZZ", "AAA"]
    assert sheet_name("a" * 40) == "a" * 31
    assert sheet_name("[]") == "Export"
    assert slug("Offert skickad / Örebro") == "offert-skickad-orebro"
    assert filename("deal", "Offert skickad", date(2026, 11, 30), "xlsx") == (
        "affarer_offert-skickad_2026-11-30.xlsx"
    )
    assert filename("company", None, date(2026, 11, 30), "csv") == "foretag_2026-11-30.csv"


@pytest.mark.parametrize(
    "column",
    [
        "access_token_enc",
        "refresh_token_enc",
        "password_hash",
        "token_hash",
        "client_secret",
        "session_id",
        "Email_HASH",
        "aws_access_key",
    ],
)
def test_the_deny_list_drops_token_like_columns(column: str) -> None:
    exporter = registry.BackupExporter(file="x.csv", table="x")
    assert DENY.search(column)
    assert exporter.allowed(["id", column, "name"]) == ["id", "name"]


def test_no_registered_exporter_names_a_denied_column_or_table() -> None:
    for exporter in registry.BACKUP_EXPORTERS.values():
        assert not DENY.search(exporter.table), exporter.file
        assert exporter.allowed(["id", "refresh_token_enc", "organization_id"]) == [
            "id",
            "organization_id",
        ]
    assert {"survivor_snapshot", "merged_snapshot"} <= registry.BACKUP_EXPORTERS[
        "merge_operations.csv"
    ].exclude


def test_exporters_register_once_with_safe_names() -> None:
    with pytest.raises(BackupRegistryError):
        register_backup_exporter("notes.csv", "notes")
    with pytest.raises(BackupRegistryError):
        register_backup_exporter("../evil.csv", "notes")
    with pytest.raises(BackupRegistryError):
        register_backup_exporter("ok.csv", "notes; drop table x")


def test_backup_text() -> None:
    assert backup_text(None) == ""
    assert backup_text(True) == "true"
    assert backup_text(-500) == "-500"
    assert backup_text(Decimal("12.50")) == "12.50"
    assert backup_text({"a": "=1"}) == '{"a": "=1"}'
    assert backup_text("=cmd") == "'=cmd"
    assert backup_text(b"\x00secret") == ""
