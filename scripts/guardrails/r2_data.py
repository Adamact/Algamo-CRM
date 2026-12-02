"""R2 no real data in the repo: email addresses, personnummer, phone numbers, data files.

Findings never contain the matched value in full (see core.mask_email / core.mask_digits).
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from pathlib import PurePosixPath

from crm.fictional.phones import is_fiction_phone

from .core import Finding, Repo, SourceFile, mask_digits, mask_email

# ---------------------------------------------------------------- email addresses

# Reserved for documentation and testing (RFC 2606 / RFC 6761).
RESERVED_EMAIL_DOMAINS = ("example.com", "example.org", "example.net")
RESERVED_EMAIL_TLDS = ("example", "test", "invalid", "localhost")

_EMAIL_RE = re.compile(
    r"(?<![\w.+-])[A-Za-z0-9][A-Za-z0-9._%+-]*@((?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,})(?![\w-])"
)


def is_reserved_domain(domain: str) -> bool:
    domain = domain.lower()
    if any(domain == d or domain.endswith("." + d) for d in RESERVED_EMAIL_DOMAINS):
        return True
    return domain.rsplit(".", 1)[-1] in RESERVED_EMAIL_TLDS


def _emails(f: SourceFile) -> list[Finding]:
    findings = []
    for number, line in f.lines():
        for match in _EMAIL_RE.finditer(line):
            if is_reserved_domain(match.group(1)):
                continue
            findings.append(
                Finding(
                    "r2-email",
                    f.path,
                    number,
                    f"email address {mask_email(match.group(0))} is not on a reserved domain "
                    "(use example.com, *.example, *.test or *.invalid)",
                    match.group(0),
                )
            )
    return findings


# ---------------------------------------------------------------- personnummer

# YYYYMMDD-NNNN, YYMMDD-NNNN, YYMMDD+NNNN (100+ years) or without separator.
_PNR_RE = re.compile(r"(?<![\d\w-])((?:19|20)?)(\d{6})([-+]?)(\d{4})(?![\d\w])")


def luhn_valid(digits: str) -> bool:
    total = 0
    for index, char in enumerate(digits):
        product = int(char) * (2 if index % 2 == 0 else 1)
        total += product - 9 if product > 9 else product
    return total % 10 == 0


def _plausible_date(yymmdd: str) -> bool:
    month, day = int(yymmdd[2:4]), int(yymmdd[4:6])
    if day > 60:  # samordningsnummer: day + 60
        day -= 60
    try:
        date(2000, month, day)  # leap year, so 29 February is accepted
    except ValueError:
        return False
    return True


def is_valid_personnummer(yymmdd: str, last4: str) -> bool:
    return _plausible_date(yymmdd) and luhn_valid(yymmdd + last4)


# Skatteverket's published test personnummer (open data, officially fictional). Values
# listed in this file pass in fixtures under tests/fixtures/, and nowhere else.
TEST_PERSONNUMMER_PATH = "tests/fixtures/import/testpersonnummer.txt"
FIXTURES_PREFIX = "tests/fixtures/"


@dataclass(frozen=True)
class TestPersonnummer:
    """The allowlist: 12-digit numbers (`YYYYMMDDNNNN`) and 10-digit ones (`YYMMDD-NNNN`,
    `YYMMDD+NNNN`), one per line; `#` starts a comment."""

    __test__ = False  # not a pytest class

    full: frozenset[str] = frozenset()
    short: frozenset[str] = frozenset()

    @classmethod
    def parse(cls, text: str | None) -> TestPersonnummer:
        full, short = set(), set()
        for line in (text or "").splitlines():
            digits = re.sub(r"[-+\s]", "", line.partition("#")[0])
            if digits.isdigit() and len(digits) == 12:
                full.add(digits)
            elif digits.isdigit() and len(digits) == 10:
                short.add(digits)
        return cls(frozenset(full), frozenset(short))

    @classmethod
    def load(cls, repo: Repo) -> TestPersonnummer:
        f = repo.get(TEST_PERSONNUMMER_PATH)
        return cls.parse(f.text if f else None)

    def allows(self, path: str, century: str, yymmdd: str, last4: str) -> bool:
        if not path.startswith(FIXTURES_PREFIX):
            return False
        ten = yymmdd + last4
        if century:
            return century + ten in self.full
        return ten in self.short or any(c + ten in self.full for c in ("19", "20"))


def personnummer_matches(text: str) -> Iterator[re.Match[str]]:
    """Personnummer-shaped values with a plausible date and a valid check digit."""
    for match in _PNR_RE.finditer(text):
        _century, yymmdd, _separator, last4 = match.groups()
        if is_valid_personnummer(yymmdd, last4):
            yield match


def _personnummer(f: SourceFile, allowed: TestPersonnummer) -> list[Finding]:
    findings = []
    for number, line in f.lines():
        for match in personnummer_matches(line):
            century, yymmdd, _separator, last4 = match.groups()
            if allowed.allows(f.path, century, yymmdd, last4):
                continue
            findings.append(
                Finding(
                    "r2-personnummer",
                    f.path,
                    number,
                    f"personnummer-like value {mask_digits(match.group(0))} has a valid check "
                    "digit (fictional numbers must have an invalid check digit, or be a "
                    f"Skatteverket test number listed in {TEST_PERSONNUMMER_PATH})",
                    match.group(0),
                )
            )
    return findings


# ---------------------------------------------------------------- phone numbers

# PTS number ranges reserved for fiction ("nummer för fiktiv användning"): the single list
# lives in the fictional-data library (#11).
# Where phone numbers are fixtures or seeds and must be fictional.
PHONE_SCOPE_PREFIXES = ("tests/", "src/crm/fictional/")

_PHONE_RE = re.compile(r"(?<![\w+])(\+46[\s-]?|0)([1-9](?:[\s-]?\d){6,9})(?![\w])")


def _phone_in_scope(path: str) -> bool:
    return path.startswith(PHONE_SCOPE_PREFIXES) or "seed" in PurePosixPath(path).name.lower()


def _phones(f: SourceFile) -> list[Finding]:
    findings = []
    for number, line in f.lines():
        for match in _PHONE_RE.finditer(line):
            national = "0" + re.sub(r"\D", "", match.group(2))
            if not 9 <= len(national) <= 10 or is_fiction_phone(national):
                continue
            findings.append(
                Finding(
                    "r2-phone",
                    f.path,
                    number,
                    f"phone number {mask_digits(match.group(0))} is outside the PTS fiction "
                    "ranges (e.g. 070-174 06 05 to 070-174 06 99)",
                    match.group(0),
                )
            )
    return findings


# ---------------------------------------------------------------- data files

# Matched against the end of the lower-cased path, so ".sql.gz" works too.
DATA_FILE_SUFFIXES = (
    ".xlsx",
    ".xlsm",
    ".xls",
    ".ods",
    ".csv",
    ".tsv",
    ".vcf",
    ".eml",
    ".msg",
    ".pst",
    ".mbox",
    ".dump",
    ".sql.gz",
    ".sqlite",
    ".sqlite3",
    ".zip",
)


def _data_file_allowed(path: str) -> bool:
    return path.startswith("tests/fixtures/") or (path.startswith("docs/") and "/examples/" in path)


def _data_files(repo: Repo) -> list[Finding]:
    return [
        Finding(
            "r2-data-file",
            f.path,
            0,
            "data or mail export file is tracked (real exports belong in private/; fictional "
            "fixtures in tests/fixtures/)",
            f.path,
        )
        for f in repo.files
        if f.path.lower().endswith(DATA_FILE_SUFFIXES) and not _data_file_allowed(f.path)
    ]


def check(repo: Repo) -> list[Finding]:
    findings = _data_files(repo)
    allowed = TestPersonnummer.load(repo)
    for f in repo.scannable():
        findings += _emails(f)
        findings += _personnummer(f, allowed)
        if _phone_in_scope(f.path):
            findings += _phones(f)
    return findings
