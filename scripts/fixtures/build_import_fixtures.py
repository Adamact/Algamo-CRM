"""Writes the shared import fixtures under tests/fixtures/import/ (#52).

    uv run python scripts/fixtures/build_import_fixtures.py [--out DIR]

Every value is invented: company names from the "Exempel/Test/Påhittade/Fiktiva/Demo"
families, emails on reserved domains, phone numbers from PTS's ranges for fiction and
organisationsnummer starting with 4 (unallocated, see crm.fictional.orgnr). The output is
deterministic (fixed document properties and dates), so running the script again leaves
no git diff; tests/unit/test_import_fixtures.py checks that. tests/fixtures/import/README.md
says what each file tests.
"""

from __future__ import annotations

import argparse
import csv
import io
import re
import unicodedata
import zipfile
from collections.abc import Sequence
from datetime import date, datetime
from pathlib import Path

import xlsxwriter

from crm.fictional.orgnr import is_valid_orgnr_luhn
from crm.fictional.phones import is_fiction_phone

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT = ROOT / "tests" / "fixtures" / "import"

# Fixed document properties, so the workbooks are byte-for-byte reproducible.
CREATED = datetime(2025, 1, 2, 9, 0, 0)
PROPERTIES = {
    "title": "Fiktiva testdata",
    "author": "Algamo CRM fixtures",
    "company": "Exempel Idrottsförening",
    "comments": "Påhittade data för importtester. Inget här är verkligt.",
    "created": CREATED,
}

# Build the parts in memory: XlsxWriter's temporary files are text files, which Windows
# writes with CRLF, so the same workbook would differ between Windows and Linux.
WORKBOOK_OPTIONS = {"in_memory": True}

NBSP = chr(0xA0)  # the thousands separator Swedish Excel writes

Row = Sequence[object]


# ------------------------------------------------------------------ fictional values


def _luhn_check_digit(nine: str) -> int:
    total = 0
    for index, char in enumerate(nine):
        digit = int(char) * (2 if index % 2 == 0 else 1)
        total += digit - 9 if digit > 9 else digit
    return (10 - total % 10) % 10


def orgnr(stem: str, *, valid: bool = True) -> str:
    """`4NNNNN-NNNN` from nine digits; no real organisation number starts with 4."""
    if len(stem) != 9 or not stem.startswith("4") or int(stem[2:4]) < 20:
        raise ValueError(f"not a fictional organisation number stem: {stem}")
    check = _luhn_check_digit(stem)
    digit = check if valid else (check + 5) % 10
    number = f"{stem[:6]}-{stem[6:]}{digit}"
    if is_valid_orgnr_luhn(number) is not valid:
        raise ValueError(number)
    return number


def phone(formatted: str) -> str:
    """A number from PTS's ranges for fiction, written the Swedish way (`070-174 06 05`)."""
    if not is_fiction_phone(re.sub(r"\D", "", formatted)):
        raise ValueError(f"not a fiction number: {formatted}")
    return formatted


def phone_as_number(formatted: str) -> int:
    """How a spreadsheet stores a phone number typed as a number: the leading zero is lost."""
    return int(re.sub(r"\D", "", phone(formatted)))


def nfd(text: str) -> str:
    """Decomposed Unicode, as macOS writes file content and names (ö = o + U+0308)."""
    return unicodedata.normalize("NFD", text)


GROSSISTEN = ("Exempel Grossisten AB", orgnr("432101234"), "grossisten.example")
TESTBYGG = ("Testbygg i Norr AB", orgnr("455502468"), "testbygg-norr.example")
TESTBYGG_FASTIGHETER = ("Testbygg i Norr Fastigheter AB", orgnr("455502470"), TESTBYGG[2])
TRANSPORTER = ("Påhittade Transporter AB", orgnr("467712345"), "pahittade-transporter.example")
FASTIGHETER = ("Fiktiva Fastigheter i Örebro AB", orgnr("428899001"), "fiktiva-fastigheter.example")
AKERI = ("Demo Åkeri & Co AB", orgnr("436610203"), "demo-akeri.example")
CAFE = ("Exempel Café Ängelholm HB", orgnr("493030405"), "cafe-angelholm.example")


# ------------------------------------------------------------------ writers


def _csv_text(rows: Sequence[Row], *, delimiter: str, quote_all: bool = False) -> str:
    buffer = io.StringIO()
    writer = csv.writer(
        buffer,
        delimiter=delimiter,
        lineterminator="\r\n",
        quoting=csv.QUOTE_ALL if quote_all else csv.QUOTE_MINIMAL,
    )
    writer.writerows(rows)
    return buffer.getvalue()


def _write(out: Path, name: str, data: bytes) -> None:
    (out / name).write_bytes(data)


def _repack(path: Path) -> None:
    """Rewrite a workbook with stored (uncompressed) parts and fixed zip metadata.

    Deflate output differs between zlib builds (CI's Linux Python and a Windows one write
    different bytes for the same XML), so XlsxWriter's own archive is only reproducible
    on one machine. Stored parts, a fixed timestamp and a fixed "made on" system make the
    file byte-for-byte the same everywhere. Excel and every parser read stored parts.
    """
    with zipfile.ZipFile(path) as archive:
        parts = [(info.filename, archive.read(info)) for info in archive.infolist()]
    with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as archive:
        for name, data in parts:
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_STORED
            info.create_system = 0
            info.external_attr = 0
            archive.writestr(info, data)


# ------------------------------------------------------------------ the fixtures


def kunder_semikolon_win1252() -> bytes:
    """Swedish Excel "CSV (semikolonavgränsad)": `sep=;` hint, `;`, Windows-1252,
    amounts with non-breaking-space thousand separators."""
    rows: list[Row] = [
        [
            "Företag",
            "Organisationsnummer",
            "Gatuadress",
            "Postnummer",
            "Ort",
            "Omsättning",
            "Kundansvarig",
            "Webbplats",
        ],
        [
            GROSSISTEN[0],
            GROSSISTEN[1],
            "Storgatan 12",
            "702 10",
            "Örebro",
            f"12{NBSP}500:-",
            "Åsa Öberg",
            f"www.{GROSSISTEN[2]}",
        ],
        [
            TESTBYGG[0],
            TESTBYGG[1],
            "Sågverksvägen 3",
            "974 31",
            "Luleå",
            f"1{NBSP}250{NBSP}000:-",
            "Märta Ängström",
            TESTBYGG[2],
        ],
        [
            TRANSPORTER[0],
            TRANSPORTER[1],
            "Hamngatan 7",
            "211 22",
            "Malmö",
            f"845{NBSP}000 kr",
            "Sören Åkesson",
            f"https://{TRANSPORTER[2]}/",
        ],
        [
            FASTIGHETER[0],
            FASTIGHETER[1],
            "Järnvägsgatan 1",
            "703 62",
            "Örebro",
            "",
            "Åsa Öberg",
            FASTIGHETER[2],
        ],
        [
            AKERI[0],
            AKERI[1],
            "Industrivägen 22",
            "981 38",
            "Kiruna",
            f"3{NBSP}400{NBSP}000,50",
            "",
            AKERI[2],
        ],
    ]
    return ("sep=;\r\n" + _csv_text(rows, delimiter=";")).encode("cp1252")


def kontakter_utf8_bom() -> bytes:
    """UTF-8 with BOM, `,`; one name in NFD; Företag matches kunder_semikolon_win1252."""
    rows: list[Row] = [
        ["Förnamn", "Efternamn", "E-post", "Telefon", "Företag", "Titel"],
        [
            "Åsa",
            "Öberg",
            f"asa.oberg@{GROSSISTEN[2]}",
            phone("070-174 06 05"),
            GROSSISTEN[0],
            "Inköpschef",
        ],
        [
            nfd("Björn"),
            nfd("Nyström"),
            f"bjorn.nystrom@{TESTBYGG[2]}",
            phone("070-174 06 42"),
            TESTBYGG[0],
            "Platschef",
        ],
        [
            "Märta",
            "Ängström",
            f"marta.angstrom@{TRANSPORTER[2]}",
            phone("040-628 04 55"),
            TRANSPORTER[0],
            "VD",
        ],
        [
            "Erik",
            "Lund",
            f"erik.lund@{FASTIGHETER[2]}",
            phone("08-4650 04 17"),
            FASTIGHETER[0],
            "Förvaltare",
        ],
        ["Lena", "Ek", "lena.ek@example.com", phone("0980-31 92 07"), AKERI[0], ""],
    ]
    return _csv_text(rows, delimiter=",").encode("utf-8-sig")


def outlook_kontakter_export() -> bytes:
    """Outlook "Exportera till fil" on Swedish Windows: every field quoted, ANSI."""
    header = [
        "Förnamn",
        "Mellannamn",
        "Efternamn",
        "Titel",
        "Företag",
        "Avdelning",
        "Befattning",
        "Gatuadress (arbete)",
        "Postort (arbete)",
        "Postnummer (arbete)",
        "Telefon (arbete)",
        "Mobiltelefon",
        "E-postadress",
        "E-posttyp",
        "Visningsnamn för e-post",
        "Anteckningar",
    ]
    rows: list[Row] = [
        header,
        [
            "Åsa",
            "",
            "Öberg",
            "",
            GROSSISTEN[0],
            "Inköp",
            "Inköpschef",
            "Storgatan 12",
            "Örebro",
            "702 10",
            phone("031-390 06 23"),
            phone("070-174 06 05"),
            f"asa.oberg@{GROSSISTEN[2]}",
            "SMTP",
            f"Åsa Öberg (asa.oberg@{GROSSISTEN[2]})",
            "",
        ],
        [
            "Sören",
            "Karl",
            "Åkesson",
            "",
            TRANSPORTER[0],
            "",
            "Säljare",
            "",
            "",
            "",
            phone("040-628 04 01"),
            "",
            f"soren.akesson@{TRANSPORTER[2]}",
            "SMTP",
            "Sören Åkesson",
            "Träffades på mässan i Malmö",
        ],
        [
            "Kajsa",
            "",
            "Holm",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            phone("070-174 06 99"),
            "kajsa.holm@example.org",
            "SMTP",
            "kajsa.holm@example.org",
            "",
        ],
    ]
    return _csv_text(rows, delimiter=",", quote_all=True).encode("cp1252")


def google_contacts_export() -> bytes:
    """Google Contacts "Google CSV": English headers, ` ::: ` between multiple values."""
    header = [
        "First Name",
        "Middle Name",
        "Last Name",
        "Phonetic First Name",
        "Phonetic Middle Name",
        "Phonetic Last Name",
        "Name Prefix",
        "Name Suffix",
        "Nickname",
        "File As",
        "Organization Name",
        "Organization Title",
        "Organization Department",
        "Birthday",
        "Notes",
        "Photo",
        "Labels",
        "E-mail 1 - Label",
        "E-mail 1 - Value",
        "Phone 1 - Label",
        "Phone 1 - Value",
    ]
    rows: list[Row] = [
        header,
        [
            "Märta",
            "",
            "Ängström",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            TRANSPORTER[0],
            "VD",
            "",
            "",
            "",
            "",
            "* myContacts",
            "* Work",
            f"marta.angstrom@{TRANSPORTER[2]} ::: marta@example.net",
            "Mobile",
            phone("070-174 06 11"),
        ],
        [
            "Björn",
            "",
            "Nyström",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            TESTBYGG[0],
            "Platschef",
            "",
            "",
            "",
            "",
            "* myContacts ::: Kunder",
            "* Work",
            f"bjorn.nystrom@{TESTBYGG[2]}",
            "Work",
            phone("08-4650 04 99"),
        ],
        [
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            CAFE[0],
            "",
            "",
            "",
            "Bara företaget",
            "",
            "* myContacts",
            "",
            f"info@{CAFE[2]}",
            "",
            "",
        ],
    ]
    return _csv_text(rows, delimiter=",").encode("utf-8")


def openoutreach_leads() -> bytes:
    """`openoutreach find N > leads.csv` (#274): its fixed English header in its order,
    UTF-8 without a BOM, `,` as the delimiter. `reason` is prose with commas and quotes;
    a lead found without the paid email lookup has an empty `email`."""
    header = [
        "email",
        "first_name",
        "last_name",
        "company",
        "title",
        "website",
        "linkedin_url",
        "reason",
        "lead_id",
        "qualified_at",
    ]
    rows = [
        header,
        [
            f"asa.oberg@{GROSSISTEN[2]}",
            "Åsa",
            "Öberg",
            GROSSISTEN[0],
            "Inköpschef",
            f"https://www.{GROSSISTEN[2]}",
            "https://www.linkedin.com/in/exempel-asa-oberg",
            'Leder inköpen på en grossist med 40 anställda, nämner "manuell uppföljning" som '
            "ett problem i en intervju, och företaget växer i Mälardalen.",
            "oo-0001",
            "2026-12-10T09:14:03Z",
        ],
        [
            "",
            "Märta",
            "Ängström",
            TESTBYGG[0],
            "VD",
            f"https://{TESTBYGG[2]}",
            "",
            "Grundare och VD; byggföretag i målgruppen, men ingen verifierad e-post köptes.",
            "oo-0002",
            "2026-12-10T09:15:41Z",
        ],
    ]
    return _csv_text(rows, delimiter=",").encode("utf-8")


def dubbletter() -> bytes:
    """Duplicates by email, org.nr and domain; conflicting values for one key; a
    corporate group (two org.nr on one domain)."""
    rows: list[Row] = [
        ["Företag", "Organisationsnummer", "Förnamn", "Efternamn", "E-post", "Telefon", "Titel"],
        [
            GROSSISTEN[0],
            GROSSISTEN[1],
            "Åsa",
            "Öberg",
            f"asa.oberg@{GROSSISTEN[2]}",
            phone("070-174 06 05"),
            "Inköpschef",
        ],
        # Same email, different spelling and conflicting phone and title.
        [
            "Exempel Grossisten Aktiebolag",
            GROSSISTEN[1].replace("-", ""),
            "Åsa",
            "Oberg",
            f"Asa.Oberg@{GROSSISTEN[2].upper()}",
            phone("070-174 06 06"),
            "Inköpsansvarig",
        ],
        # Same org.nr, another contact.
        [
            GROSSISTEN[0],
            GROSSISTEN[1],
            "Per",
            "Ström",
            f"per.strom@{GROSSISTEN[2]}",
            phone("031-390 06 01"),
            "Lager",
        ],
        # Same domain without an org.nr.
        ["Exempel Grossisten", "", "Ida", "Berg", f"ida.berg@{GROSSISTEN[2]}", "", ""],
        # A corporate group: two org.nr share one domain.
        [
            TESTBYGG[0],
            TESTBYGG[1],
            "Björn",
            "Nyström",
            f"bjorn.nystrom@{TESTBYGG[2]}",
            phone("070-174 06 42"),
            "Platschef",
        ],
        [
            TESTBYGG_FASTIGHETER[0],
            TESTBYGG_FASTIGHETER[1],
            "Karin",
            "Nyström",
            f"karin.nystrom@{TESTBYGG_FASTIGHETER[2]}",
            phone("070-174 06 43"),
            "Förvaltare",
        ],
        # An exact duplicate row.
        [
            TESTBYGG[0],
            TESTBYGG[1],
            "Björn",
            "Nyström",
            f"bjorn.nystrom@{TESTBYGG[2]}",
            phone("070-174 06 42"),
            "Platschef",
        ],
    ]
    return _csv_text(rows, delimiter=";").encode("utf-8")


def trasig() -> bytes:
    """Invalid emails, Luhn-invalid org.nr, unparsable dates and ragged rows."""
    rows: list[Row] = [
        ["Företag", "Organisationsnummer", "E-post", "Kund sedan", "Belopp"],
        [
            GROSSISTEN[0],
            orgnr("432101234", valid=False),
            "asa.oberg.example.com",
            "2025-03-14",
            "12 500",
        ],
        [TESTBYGG[0], "45550-2468", "bjorn@", "31/02/2025", "ett tusen"],
        [TRANSPORTER[0], orgnr("467712345", valid=False), "marta@@example.com", "igår", ""],
        [AKERI[0], "ABC123-4567", "lena ek@example.com", "2025-13-01"],
        [CAFE[0], CAFE[1], "info@cafe-angelholm", "14 mars", "1,5,0", "extra", "kolumner"],
        [],
        ["Bara ett fält"],
    ]
    return _csv_text(rows, delimiter=",").encode("utf-8")


def tom() -> bytes:
    """Headers only."""
    return _csv_text([["Företag", "Organisationsnummer", "E-post"]], delimiter=",").encode("utf-8")


def sponsorer_partnerorg(path: Path) -> None:
    """A partner organization's sponsor workbook: an empty first row, merged headers, a
    hidden sheet, a formula with a cached value, a serial date, numbers that lost their
    leading zero or space, and a 12-digit number shown in scientific notation."""
    workbook = xlsxwriter.Workbook(str(path), WORKBOOK_OPTIONS)
    workbook.set_properties(PROPERTIES)
    title = workbook.add_format({"bold": True, "font_size": 14, "align": "center"})
    group = workbook.add_format({"bold": True, "align": "center", "bg_color": "#DDEBF7"})
    head = workbook.add_format({"bold": True, "bottom": 1})
    day = workbook.add_format({"num_format": "yyyy-mm-dd"})
    money = workbook.add_format({"num_format": "# ##0"})
    scientific = workbook.add_format({"num_format": "0.00E+00"})

    sheet = workbook.add_worksheet("Sponsorer 2025")
    # Row 1 is left empty on purpose.
    sheet.merge_range("A2:K2", f"Sponsorer 2025 {chr(0x2013)} Exempel Idrottsförening", title)
    sheet.merge_range("A3:D3", "Företag", group)
    sheet.merge_range("E3:H3", "Avtal", group)
    sheet.merge_range("I3:K3", "Kontaktperson", group)
    headers = [
        "Företag",
        "Org.nr (12 siffror)",
        "Postnummer",
        "Ort",
        "Nivå",
        "Per månad",
        "Per år",
        "Avtal från",
        "Namn",
        "Telefon",
        "E-post",
    ]
    sheet.write_row(3, 0, headers, head)
    sponsors = [
        (
            GROSSISTEN,
            70210,
            "Örebro",
            "Guld",
            2500,
            date(2025, 3, 14),
            "Åsa Öberg",
            "070-174 06 05",
        ),
        (
            TESTBYGG,
            97431,
            "Luleå",
            "Silver",
            1200,
            date(2025, 1, 15),
            nfd("Björn Nyström"),
            "08-4650 04 17",
        ),
        (
            TRANSPORTER,
            21122,
            "Malmö",
            "Brons",
            500,
            date(2024, 11, 1),
            "Märta Ängström",
            "040-628 04 55",
        ),
        (AKERI, 98138, "Kiruna", "Silver", 1200, date(2025, 2, 3), "Lena Ek", "0980-31 92 07"),
    ]
    for offset, (company, postnummer, ort, level, monthly, since, name, national) in enumerate(
        sponsors
    ):
        row = 4 + offset
        excel_row = row + 1
        twelve = int("16" + company[1].replace("-", ""))
        sheet.write_string(row, 0, company[0])
        sheet.write_number(row, 1, twelve, scientific)
        sheet.write_number(row, 2, postnummer)  # "702 10" stored as a number
        sheet.write_string(row, 3, ort)
        sheet.write_string(row, 4, level)
        sheet.write_number(row, 5, monthly, money)
        # A calculated cell with its cached value, as Excel saves it.
        sheet.write_formula(row, 6, f"=F{excel_row}*12", money, monthly * 12)
        sheet.write_datetime(row, 7, datetime.combine(since, datetime.min.time()), day)
        sheet.write_string(row, 8, name)
        sheet.write_number(row, 9, phone_as_number(national))  # the leading zero is lost
        local = unicodedata.normalize("NFKD", name.split()[0].lower())
        ascii_local = local.encode("ascii", "ignore").decode()
        sheet.write_string(row, 10, f"{ascii_local}@{company[2]}")
    sheet.set_column("A:A", 30)
    sheet.set_column("B:B", 12)
    sheet.set_column("H:H", 12)
    sheet.set_column("I:K", 24)

    contacts = workbook.add_worksheet("Kontakter")
    contacts.write_row(0, 0, ["Förnamn", "Efternamn", "Företag", "E-post", "Mobil"], head)
    people = [
        ("Åsa", "Öberg", GROSSISTEN, "asa.oberg", "070-174 06 05"),
        ("Per", "Ström", GROSSISTEN, "per.strom", "070-174 06 07"),
        ("Märta", "Ängström", TRANSPORTER, "marta.angstrom", "070-174 06 11"),
    ]
    for row, (first, last, company, local, national) in enumerate(people, start=1):
        contacts.write_string(row, 0, first)
        contacts.write_string(row, 1, last)
        contacts.write_string(row, 2, company[0])
        contacts.write_string(row, 3, f"{local}@{company[2]}")
        contacts.write_number(row, 4, phone_as_number(national))

    hidden = workbook.add_worksheet("Nivåer")
    hidden.write_row(0, 0, ["Nivå", "Per månad"], head)
    for row, (level, amount) in enumerate((("Guld", 2500), ("Silver", 1200), ("Brons", 500)), 1):
        hidden.write_string(row, 0, level)
        hidden.write_number(row, 1, amount)
    hidden.hide()

    workbook.close()


def mac_1904(path: Path) -> None:
    """One sheet with dates in the 1904 date system (old Excel for Mac)."""
    workbook = xlsxwriter.Workbook(str(path), {**WORKBOOK_OPTIONS, "date_1904": True})
    workbook.set_properties(PROPERTIES)
    day = workbook.add_format({"num_format": "yyyy-mm-dd"})
    head = workbook.add_format({"bold": True})
    sheet = workbook.add_worksheet("Kunder")
    sheet.write_row(0, 0, ["Företag", "Kund sedan", "Senast kontaktad"], head)
    for row, (company, since, contacted) in enumerate(
        (
            (CAFE[0], date(2019, 5, 20), date(2025, 3, 14)),
            (FASTIGHETER[0], date(2021, 9, 1), date(2024, 12, 30)),
        ),
        start=1,
    ):
        sheet.write_string(row, 0, company)
        sheet.write_datetime(row, 1, datetime.combine(since, datetime.min.time()), day)
        sheet.write_datetime(row, 2, datetime.combine(contacted, datetime.min.time()), day)
    sheet.set_column("A:A", 32)
    sheet.set_column("B:C", 16)
    workbook.close()


CSV_FIXTURES = {
    "kunder_semikolon_win1252.csv": kunder_semikolon_win1252,
    "kontakter_utf8_bom.csv": kontakter_utf8_bom,
    "outlook_kontakter_export.csv": outlook_kontakter_export,
    "google_contacts_export.csv": google_contacts_export,
    "openoutreach_leads.csv": openoutreach_leads,
    "dubbletter.csv": dubbletter,
    "trasig.csv": trasig,
    "tom.csv": tom,
}
WORKBOOK_FIXTURES = {
    "sponsorer_partnerorg.xlsx": sponsorer_partnerorg,
    "mac_1904.xlsx": mac_1904,
}


def build(out: Path) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for name, make in CSV_FIXTURES.items():
        _write(out, name, make())
        written.append(out / name)
    for name, make_workbook in WORKBOOK_FIXTURES.items():
        make_workbook(out / name)
        _repack(out / name)
        written.append(out / name)
    return written


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="target folder")
    args = parser.parse_args(argv)
    for path in build(args.out):
        print(path.name)


if __name__ == "__main__":
    main()
