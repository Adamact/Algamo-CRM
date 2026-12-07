"""Shared types for the guardrail rules: tracked files, findings and masking."""

from __future__ import annotations

import fnmatch
import re
import subprocess
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

# Files whose bytes are kept for scripts/guardrails/spreadsheet_fixtures.py.
RAW_SUFFIXES = (".xlsx", ".xlsm", ".csv", ".tsv")

# Rule samples contain violations on purpose; no rule ever scans them.
SAMPLES_DIR = "scripts/guardrails/samples/"


@dataclass(frozen=True)
class SourceFile:
    """A tracked file. `text` is None for binary or non-UTF-8 files. `raw` holds the bytes
    of spreadsheet and delimited data files only (RAW_SUFFIXES), for the rule that looks
    inside them."""

    path: str
    text: str | None
    raw: bytes | None = field(default=None, repr=False, compare=False)

    @property
    def suffix(self) -> str:
        return PurePosixPath(self.path).suffix.lower()

    def lines(self) -> Iterator[tuple[int, str]]:
        if self.text is None:
            return iter(())
        return enumerate(self.text.splitlines(), start=1)


@dataclass(frozen=True)
class Finding:
    """One violation. `display` is what is printed (masked for data rules); `value` is the
    raw match, used only for allowlist matching and never printed."""

    rule: str
    path: str
    line: int
    message: str
    value: str = field(default="", repr=False)

    def render(self) -> str:
        location = f"{self.path}:{self.line}" if self.line else self.path
        return f"{location}: [{self.rule}] {self.message}"


@dataclass
class Repo:
    """The set of tracked files the rules look at."""

    files: list[SourceFile]

    def __post_init__(self) -> None:
        self.paths = frozenset(f.path for f in self.files)
        self.dirs = frozenset(
            str(parent) for p in self.paths for parent in PurePosixPath(p).parents
        )

    def get(self, path: str) -> SourceFile | None:
        return next((f for f in self.files if f.path == path), None)

    def exists(self, path: str) -> bool:
        return path in self.paths or path in self.dirs

    def scannable(self) -> Iterator[SourceFile]:
        """Text files the content rules scan: everything except binaries and rule samples."""
        for f in self.files:
            if f.text is not None and not f.path.startswith(SAMPLES_DIR):
                yield f

    @classmethod
    def from_git(cls, root: Path) -> Repo:
        out = subprocess.run(
            ["git", "ls-files", "-z"],  # noqa: S607 - git from PATH, fixed arguments
            cwd=root,
            check=True,
            capture_output=True,
        ).stdout
        files = []
        for raw in out.split(b"\0"):
            if not raw:
                continue
            path = raw.decode("utf-8")
            full = root / path
            if not full.is_file():  # deleted in the working tree but still in the index
                continue
            data = full.read_bytes()
            kept = data if path.lower().endswith(RAW_SUFFIXES) else None
            files.append(SourceFile(path, _decode(data), kept))
        return cls(files)

    @classmethod
    def from_mapping(cls, files: dict[str, str | bytes | None]) -> Repo:
        """Text files as str; binary files as bytes (kept in `raw`) or None."""
        return cls(
            [
                SourceFile(path, None, content)
                if isinstance(content, bytes)
                else SourceFile(path, content)
                for path, content in files.items()
            ]
        )


def _decode(data: bytes) -> str | None:
    if b"\0" in data[:8192]:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def path_matches(path: str, patterns: Iterable[str]) -> bool:
    return any(fnmatch.fnmatchcase(path, pattern) for pattern in patterns)


def mask_email(value: str) -> str:
    """k***@f***.se: enough to find the line, never the whole address."""
    local, _, domain = value.partition("@")
    host, _, tld = domain.rpartition(".")
    return f"{local[:1]}***@{host[:1]}***.{tld}"


def mask_digits(value: str) -> str:
    """Keep the first two digits, mask every other digit."""
    seen = 0

    def repl(match: re.Match[str]) -> str:
        nonlocal seen
        seen += 1
        return match.group(0) if seen <= 2 else "*"

    return re.sub(r"\d", repl, value)
