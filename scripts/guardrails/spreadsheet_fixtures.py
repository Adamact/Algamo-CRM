"""R2 inside spreadsheets: the email and personnummer rules for every cell of a tracked
`.xlsx`/`.xlsm` workbook, and for delimited files that are not UTF-8.

The text rules in r2_data.py read UTF-8 text only, so a workbook (a zip archive) or a
Windows-1252 CSV would otherwise go unchecked. Findings name the file, sheet and cell,
never the matched value. Standard library only, like every guardrail rule.
"""

from __future__ import annotations

import io
import posixpath
import re
import zipfile
from collections.abc import Iterator
from xml.etree import ElementTree as ET

from .core import SAMPLES_DIR, Finding, Repo, SourceFile
from .r2_data import (
    _EMAIL_RE,
    TEST_PERSONNUMMER_PATH,
    TestPersonnummer,
    is_reserved_domain,
    personnummer_matches,
)

WORKBOOK_SUFFIXES = (".xlsx", ".xlsm")
DELIMITED_SUFFIXES = (".csv", ".tsv")

_SHARED_STRINGS = "xl/sharedStrings.xml"
_MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_PKG_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"

# A number cell holds what Excel stored, e.g. 1.9121212E11 for a 12-digit number.
_FLOAT_RE = re.compile(r"-?\d+(?:\.\d+)?[eE][+-]?\d+|-?\d+\.0+")


def _plain_number(value: str) -> str:
    """`1.912121212E9` -> `1912121212`, so a number cell is checked as its digits."""
    if not _FLOAT_RE.fullmatch(value):
        return value
    number = float(value)
    return str(int(number)) if number.is_integer() and abs(number) < 1e15 else value


def _parse(archive: zipfile.ZipFile, part: str) -> ET.Element:
    return ET.fromstring(archive.read(part))  # noqa: S314 - tracked files only


def _text(element: ET.Element | None) -> str:
    return "".join(element.itertext()) if element is not None else ""


def _shared_strings(archive: zipfile.ZipFile) -> list[str]:
    if _SHARED_STRINGS not in archive.namelist():
        return []
    root = _parse(archive, _SHARED_STRINGS)
    return ["".join(_text(t) for t in si.iter(f"{_MAIN}t")) for si in root.iter(f"{_MAIN}si")]


def _sheets(archive: zipfile.ZipFile) -> list[tuple[str, str]]:
    """(sheet name, part name) for every worksheet, hidden ones included."""
    names = set(archive.namelist())
    targets: dict[str, str] = {}
    if "xl/_rels/workbook.xml.rels" in names:
        for rel in _parse(archive, "xl/_rels/workbook.xml.rels").iter(f"{_PKG_REL}Relationship"):
            target = rel.get("Target", "")
            part = target.lstrip("/") if target.startswith("/") else posixpath.join("xl", target)
            targets[rel.get("Id", "")] = posixpath.normpath(part)
    found: list[tuple[str, str]] = []
    if "xl/workbook.xml" in names:
        for sheet in _parse(archive, "xl/workbook.xml").iter(f"{_MAIN}sheet"):
            part = targets.get(sheet.get(f"{_REL}id", ""), "")
            if part in names:
                found.append((sheet.get("name", part), part))
    listed = {part for _, part in found}
    # Worksheet parts the workbook does not list are still content.
    found += [
        (posixpath.basename(part), part)
        for part in sorted(names - listed)
        if part.startswith("xl/worksheets/") and part.endswith(".xml")
    ]
    return found


def _cells(
    archive: zipfile.ZipFile, part: str, shared: list[str], used: set[int]
) -> Iterator[tuple[str, str]]:
    """(cell reference, text) for every cell value and formula of one worksheet. Records
    in `used` which shared strings the cells point at."""
    for cell in _parse(archive, part).iter(f"{_MAIN}c"):
        ref = cell.get("r", "?")
        kind = cell.get("t", "n")
        value = _text(cell.find(f"{_MAIN}v"))
        if kind == "s":
            index = int(value) if value.isdigit() else -1
            used.add(index)
            value = shared[index] if 0 <= index < len(shared) else ""
        elif kind == "inlineStr":
            value = _text(cell.find(f"{_MAIN}is"))
        elif kind == "n":
            value = _plain_number(value)
        if value:
            yield ref, value
        formula = _text(cell.find(f"{_MAIN}f"))
        if formula:
            yield ref, formula


def _other_parts(archive: zipfile.ZipFile, sheet_parts: set[str]) -> Iterator[tuple[str, str]]:
    """(part name, text) for the remaining XML parts, such as document properties and
    comments. Shared strings are checked through the cells that use them."""
    for part in sorted(archive.namelist()):
        if part in sheet_parts or part == _SHARED_STRINGS or not part.endswith((".xml", ".vml")):
            continue
        try:
            root = _parse(archive, part)
        except ET.ParseError:
            continue
        text = " ".join(t.strip() for t in root.itertext() if t.strip())
        if text:
            yield part, text


def _check_text(path: str, where: str, text: str, allowed: TestPersonnummer) -> Iterator[Finding]:
    for match in _EMAIL_RE.finditer(text):
        if not is_reserved_domain(match.group(1)):
            yield Finding(
                "r2-email",
                path,
                0,
                f"{where}: email address is not on a reserved domain "
                "(use example.com, *.example, *.test or *.invalid)",
                match.group(0),
            )
    for match in personnummer_matches(text):
        century, yymmdd, _separator, last4 = match.groups()
        if not allowed.allows(path, century, yymmdd, last4):
            yield Finding(
                "r2-personnummer",
                path,
                0,
                f"{where}: personnummer-like value has a valid check digit (use a "
                f"Skatteverket test number listed in {TEST_PERSONNUMMER_PATH})",
                match.group(0),
            )


def _unreadable(path: str) -> Finding:
    return Finding("r2-spreadsheet", path, 0, "workbook cannot be read, so its cells are unchecked")


def _workbook(f: SourceFile, allowed: TestPersonnummer) -> list[Finding]:
    try:
        archive = zipfile.ZipFile(io.BytesIO(f.raw or b""))
    except zipfile.BadZipFile:
        return [_unreadable(f.path)]
    findings: list[Finding] = []
    with archive:
        try:
            shared = _shared_strings(archive)
            sheets = _sheets(archive)
            used: set[int] = set()
            for name, part in sheets:
                for ref, value in _cells(archive, part, shared, used):
                    findings += _check_text(f.path, f'sheet "{name}" cell {ref}', value, allowed)
            for index, value in enumerate(shared):
                if index not in used:  # left behind by a deleted cell, still in the file
                    where = f"shared string {index} (no cell uses it)"
                    findings += _check_text(f.path, where, value, allowed)
            for part, text in _other_parts(archive, {part for _, part in sheets}):
                findings += _check_text(f.path, f"part {part}", text, allowed)
        except (ET.ParseError, KeyError, zipfile.BadZipFile):
            findings.append(_unreadable(f.path))
    return findings


def _delimited(f: SourceFile, allowed: TestPersonnummer) -> list[Finding]:
    """A CSV that is not UTF-8 (a Swedish Excel save is Windows-1252): decode and check it
    line by line. UTF-8 files are already covered by r2_data."""
    text = (f.raw or b"").decode("cp1252", errors="replace")
    findings: list[Finding] = []
    for number, line in enumerate(text.splitlines(), start=1):
        findings += _check_text(f.path, f"line {number}", line, allowed)
    return findings


def check(repo: Repo) -> list[Finding]:
    allowed = TestPersonnummer.load(repo)
    findings: list[Finding] = []
    for f in repo.files:
        if f.raw is None or f.path.startswith(SAMPLES_DIR):
            continue
        lowered = f.path.lower()
        if lowered.endswith(WORKBOOK_SUFFIXES):
            findings += _workbook(f, allowed)
        elif lowered.endswith(DELIMITED_SUFFIXES) and f.text is None:
            findings += _delimited(f, allowed)
    return findings
