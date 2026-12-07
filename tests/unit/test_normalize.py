"""The normalization library (#53) with Swedish examples, the shared vectors of the
browser twins, and the package's own rules (no I/O imports, no Swedish text, org.nr rules
owned by #34)."""

import ast
import json
import string
import time
import unicodedata
from datetime import date
from pathlib import Path

import pytest

from crm.domain import org_number as org_rules
from crm.normalize import (
    PersonName,
    escape_csv_cell,
    excel_serial_to_date,
    is_swedish_mobile,
    looks_like_personal_id,
    normalize_amount,
    normalize_boolean,
    normalize_date,
    normalize_domain,
    normalize_email,
    normalize_emails,
    normalize_linkedin,
    normalize_org_number,
    normalize_phone,
    normalize_text,
    person_name_key,
    split_full_name,
    tidy_name,
    unescape_csv_cell,
    validate_company,
    validate_contact,
    validate_deal,
)
from crm.normalize import org_number as org_adapter

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "src" / "crm" / "normalize"
VECTORS = json.loads((ROOT / "tests/fixtures/normalize/vectors.json").read_text(encoding="utf-8"))


def fill_check_digit(template: str) -> str:
    """`?` -> the check digit that makes the number valid, `!` -> a wrong one (R2: no
    valid personnummer is stored in the repository)."""
    marker = "?" if "?" in template else "!" if "!" in template else None
    if marker is None:
        return template
    for digit in string.digits:
        candidate = template.replace(marker, digit)
        core = "".join(ch for ch in candidate if ch.isdigit())[-10:]
        if org_rules.luhn_valid(core):
            if marker == "?":
                return candidate
            return template.replace(marker, str((int(digit) + 1) % 10))
    raise AssertionError(template)


# --- text and email ---------------------------------------------------------------------


def test_text_is_nfc_trimmed_and_cleaned() -> None:
    decomposed = unicodedata.normalize("NFD", "Åsa Öberg")
    assert decomposed != "Åsa Öberg"
    assert normalize_text(f"  {decomposed}{chr(0x200B)} {chr(0xA0)} ").value == "Åsa Öberg"
    assert normalize_text("x" * 201, "name").issues[0].code == "too_long"
    assert normalize_text("  ").value is None
    assert normalize_text("rad 1\r\n  rad   2", "note").value == "rad 1\nrad 2"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("ANNA@Example.COM", "anna@example.com"),
        ("mailto:anna@example.com", "anna@example.com"),
        ("<anna@example.com>", "anna@example.com"),
        ("Anna Svensson <anna@example.com>", "anna@example.com"),
        ("bo@exämpel.example", "bo@xn--exmpel-cua.example"),
    ],
)
def test_email_forms(raw: str, expected: str) -> None:
    assert normalize_email(raw).value == expected


def test_several_and_invalid_emails() -> None:
    found = normalize_emails("anna@example.com; bo@example.com, cia@example.com")
    assert found.value == ("anna@example.com", "bo@example.com", "cia@example.com")
    single = normalize_email("anna@example.com bo@example.com")
    assert single.value == "anna@example.com" and single.issues[0].code == "several_emails"
    assert normalize_email("inte en adress").issues[0].code == "invalid_email"
    assert normalize_email("a@b").issues[0].code == "invalid_email"


# --- phone ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected", "issue"),
    [
        ("070-174 06 50", "+46701740650", None),
        ("+46 70 174 06 50", "+46701740650", None),
        ("+46 (0)70-174 06 50", "+46701740650", None),
        ("0046701740650", "+46701740650", None),
        ("701740650", "+46701740650", "phone_leading_zero_restored"),
        (701740650, "+46701740650", "phone_leading_zero_restored"),
        ("08-465 004 50", "+46846500450", None),
        ("ring mig", "ring mig", "phone_unparsed"),
    ],
)
def test_phone_forms(raw: str | int, expected: str, issue: str | None) -> None:
    result = normalize_phone(raw)
    assert result.value == expected
    assert [i.code for i in result.issues] == ([issue] if issue else [])


def test_swedish_mobile() -> None:
    assert is_swedish_mobile("+46701740650")
    assert not is_swedish_mobile("+46846500450")


# --- org.nr and personnummer ---------------------------------------------------------


def _valid_org(nine: str) -> str:
    return nine + org_rules.check_digit(nine)


def test_org_number_import_forms() -> None:
    digits = _valid_org("556677889")
    formatted = f"{digits[:6]}-{digits[6:]}"
    assert normalize_org_number(f"16{digits[:6]}-{digits[6:]}").value == formatted
    assert normalize_org_number(f"SE{digits}01").value == formatted
    assert normalize_org_number(int(digits)).value == formatted
    assert normalize_org_number(float(digits)).value == formatted
    wrong = digits[:-1] + str((int(digits[-1]) + 1) % 10)
    assert normalize_org_number(wrong).issues[0].code == "invalid_org_number"


def test_an_enskild_firma_number_warns() -> None:
    personal = fill_check_digit("811218987?")
    result = normalize_org_number(personal)
    assert result.ok and result.issues[0].code == "org_number_is_personal_id"


def test_org_numbers_delegate_to_the_34_module(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    original = org_rules.validate_org_number

    def spy(value: str | None) -> org_rules.OrgNumberResult:
        calls.append(str(value))
        return original(value)

    monkeypatch.setattr(org_adapter.rules, "validate_org_number", spy)
    normalize_org_number(_valid_org("556677889"))
    assert calls


def test_no_luhn_implementation_in_the_package() -> None:
    for path in PACKAGE.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "def luhn" not in text and "% 10" not in text, path.name


@pytest.mark.parametrize("case", VECTORS["personal_id"], ids=lambda c: str(c["input"]))
def test_personal_id_vectors(case: dict) -> None:
    assert looks_like_personal_id(fill_check_digit(case["input"])) is case["expected"]


@pytest.mark.parametrize("case", VECTORS["csv_escape"], ids=lambda c: repr(c["input"]))
def test_csv_escape_vectors(case: dict) -> None:
    assert escape_csv_cell(case["input"]) == case["expected"]


@pytest.mark.parametrize("value", ["=1+1", "+46 70 174 06 50", "-500", "vanlig text", "'citat"])
def test_csv_escaping_round_trips(value: str) -> None:
    assert unescape_csv_cell(escape_csv_cell(value)) == value


def test_csv_escape_is_the_27_writer() -> None:
    from crm.common.csv_safe import csv_lines

    line = list(csv_lines(["x"], [["=HYPERLINK(1)"]]))[1].strip()
    assert line == escape_csv_cell("=HYPERLINK(1)")


# --- web, names ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://www.exempel.example/kontakt?x=1", "exempel.example"),
        ("WWW.Exempel.Example:8080", "exempel.example"),
        ("exämpel.example", "xn--exmpel-cua.example"),
        ("anna@exempel.example", "exempel.example"),
    ],
)
def test_domains(raw: str, expected: str) -> None:
    assert normalize_domain(raw).value == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("linkedin.com/in/anna-berg", "https://www.linkedin.com/in/anna-berg"),
        ("https://se.linkedin.com/in/anna-berg/?trk=x", "https://www.linkedin.com/in/anna-berg"),
        (
            "http://m.linkedin.com/company/exempel-ab/",
            "https://www.linkedin.com/company/exempel-ab",
        ),
        (
            "https://www.linkedin.com/in/%C3%A5sa-%C3%B6berg",
            "https://www.linkedin.com/in/%C3%A5sa-%C3%B6berg",
        ),
    ],
)
def test_linkedin(raw: str, expected: str) -> None:
    assert normalize_linkedin(raw).value == expected
    assert normalize_linkedin("https://example.com/in/x").issues[0].code == "invalid_linkedin_url"


def test_person_names() -> None:
    assert split_full_name("Svensson, Anna") == PersonName("Anna", "Svensson")
    assert split_full_name("Carl af Klint").last == "af Klint"
    assert split_full_name("Anna van der Berg").last == "van der Berg"
    assert split_full_name("ANNA SVENSSON") == PersonName("Anna", "Svensson")
    assert tidy_name("McDonald") == "McDonald" and tidy_name("af Klint") == "af Klint"
    assert person_name_key("Åsa", "Öberg") == person_name_key("asa", "  OBERG ") == "asa oberg"


# --- dates, amounts, booleans -----------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2026-11-30", date(2026, 11, 30)),
        ("2026-11-30 14:00", date(2026, 11, 30)),
        ("30/11/2026", date(2026, 11, 30)),
        ("30.11.2026", date(2026, 11, 30)),
        ("30 nov 2026", date(2026, 11, 30)),
        ("30 november 2026", date(2026, 11, 30)),
        ("1 maj 2026", date(2026, 5, 1)),
        ("45730", date(2025, 3, 14)),
        (45730, date(2025, 3, 14)),
    ],
)
def test_dates(raw: str | int, expected: date) -> None:
    assert normalize_date(raw).value == expected


def test_excel_serials_in_both_systems() -> None:
    assert excel_serial_to_date(59) == date(1900, 2, 28)
    assert excel_serial_to_date(60) == date(1900, 2, 28)  # Excel's fake 1900-02-29
    assert excel_serial_to_date(61) == date(1900, 3, 1)
    assert excel_serial_to_date(44268, "1904") == date(2025, 3, 14)
    assert normalize_date(44268, "1904").value == date(2025, 3, 14)


def test_ambiguous_and_invalid_dates() -> None:
    result = normalize_date("01/02/2026")
    assert result.value == date(2026, 2, 1) and result.issues[0].code == "ambiguous_date"
    assert normalize_date("30/02/2026").issues[0].code == "invalid_date"
    assert normalize_date("igår").issues[0].code == "invalid_date"


@pytest.mark.parametrize(
    ("raw", "minor", "currency", "issue"),
    [
        ("12" + chr(0xA0) + "500:-", 1_250_000, "SEK", None),
        ("12" + chr(0x202F) + "500 kr", 1_250_000, "SEK", None),
        ("1 234,50", 123_450, "SEK", None),
        ("99,95 €", 9_995, "EUR", None),
        ("1.234,50 SEK", 123_450, "SEK", None),
        ("1,200", 120_000, "SEK", "ambiguous_amount"),
        ("-500", -50_000, "SEK", "negative_amount"),
    ],
)
def test_amounts(raw: str, minor: int, currency: str, issue: str | None) -> None:
    result = normalize_amount(raw)
    assert result.value is not None
    assert (result.value.minor, result.value.currency) == (minor, currency)
    assert [i.code for i in result.issues] == ([issue] if issue else [])


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("Ja", True), ("N", False), ("x", True), ("", False), ("1", True), ("no", False)],
)
def test_booleans(raw: str, expected: bool) -> None:
    assert normalize_boolean(raw).value is expected


# --- whole records ---------------------------------------------------------------------


def test_record_validation() -> None:
    company = validate_company({"name": "  Exempel  AB ", "phone": "070-174 06 50"})
    assert company.ok and company.values == {"name": "Exempel AB", "phone": "+46701740650"}
    assert validate_company({"phone": "070"}).issues["name"][0].code == "required_missing"
    contact = validate_contact({"full_name": "Svensson, Anna"})
    assert contact.ok and contact.values == {"first_name": "Anna", "last_name": "Svensson"}
    assert validate_contact({"job_title": "VD"}).issues[""][0].code == "required_missing"
    assert validate_deal({"company_id": "c1", "stage_id": "s1"}).ok
    assert not validate_deal({"amount": "100"}).ok
    deal = validate_deal(
        {"name": "Sponsring 2027", "amount": "12 500 kr", "expected_close_date": "30/11/2026"}
    )
    assert deal.values["amount_minor"] == 1_250_000 and deal.values["currency"] == "SEK"
    assert str(deal.values["expected_close_date"]) == "2026-11-30"


# --- package rules --------------------------------------------------------------------


def test_the_package_imports_no_io() -> None:
    banned = ("crm.db", "crm.core.db", "crm.api", "httpx", "psycopg", "redis", "requests")
    for path in PACKAGE.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for name in names:
                assert not name.startswith(banned), f"{path.name} imports {name}"


def test_issue_codes_are_keys_not_swedish_text() -> None:
    for path in PACKAGE.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "id", None) in (
                "Issue",
                "error",
                "warning",
            ):
                codes = [a.value for a in node.args if isinstance(a, ast.Constant)]
                for code in codes:
                    if isinstance(code, str) and code in ("error", "warning"):
                        continue
                    if isinstance(code, str):
                        assert code.isascii() and " " not in code, (path.name, code)


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="time.tzset is POSIX only (runs in CI)")
@pytest.mark.parametrize("tz", ["UTC", "Europe/Stockholm"])
def test_results_do_not_depend_on_the_time_zone(tz: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TZ", tz)
    time.tzset()
    try:
        assert normalize_date("2026-11-30 23:30").value == date(2026, 11, 30)
        assert normalize_date(45730).value == date(2025, 3, 14)
        assert normalize_date("30 nov 2026").value == date(2026, 11, 30)
    finally:
        monkeypatch.undo()
        time.tzset()


def test_the_import_note_keeps_its_lines() -> None:
    """ "Lägg i anteckning" (#57): one line per column, kept for the note at commit."""
    note = "Nivå: Guld\nTidigare ansvarig: Lena"
    assert (
        validate_contact({"email": "a@example.com", "import_note": note}).values["import_note"]
        == note
    )
    assert (
        validate_company({"name": "Exempel AB", "import_note": note}).values["import_note"] == note
    )
    assert validate_deal({"name": "Årsavtal", "import_note": note}).values["import_note"] == note
