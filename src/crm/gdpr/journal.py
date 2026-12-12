"""The GDPR erasure journal (#116): one JSON line per erasure, outside the database.

A backup taken before an erasure still holds the erased person, and a database restored
from it has no record that the erasure happened. So each erasure appends

    {"erasure_id": ..., "org_id": ..., "contact_id": ..., "email_hashes": [...],
     "erased_at": ...}

to `<GDPR_JOURNAL_DIR>/YYYY-MM.jsonl` (ids and keyed hashes, no name and no address)
before its transaction commits, and `crm gdpr-replay-erasures` (crm.gdpr.replay) runs the
entries again after a restore. Every backup run uploads the directory, encrypted (#110).

An organization purged after offboarding (#118) appends

    {"kind": "org_purge", "org_id": ..., "purged_at": ...}

before its first row is deleted, so a restore from an older backup does not bring the
organization back: the replay purges it again. Lines without `kind` are erasures.

The line is written and fsynced before the commit: if the write fails the erasure is
aborted with nothing deleted. If the commit fails after the line was written, the line
stays and a later replay erases the person, which is what the admin asked for.
"""

import json
import os
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

# See `append`: readable by crm-backup through the directory's default ACL.
JOURNAL_FILE_MODE = 0o640


class JournalError(Exception):
    """The journal could not be written; the erasure must not be committed."""


@dataclass(frozen=True)
class JournalEntry:
    erasure_id: UUID
    org_id: UUID
    contact_id: UUID
    email_hashes: tuple[str, ...]
    erased_at: datetime
    # False for an erasure that adds no suppression (#138: an unconfirmed newsletter
    # signup purged); a replay then adds none either. Written only when false, so older
    # lines read as true.
    suppress: bool = True

    def to_line(self) -> str:
        line: dict[str, object] = {
            "erasure_id": str(self.erasure_id),
            "org_id": str(self.org_id),
            "contact_id": str(self.contact_id),
            "email_hashes": list(self.email_hashes),
            "erased_at": self.erased_at.astimezone(UTC).isoformat(),
        }
        if not self.suppress:
            line["suppress"] = False
        return json.dumps(line, separators=(",", ":"))


@dataclass(frozen=True)
class OrgPurgeEntry:
    """An organization deleted after offboarding (#118): its id and when, nothing else."""

    org_id: UUID
    purged_at: datetime

    def to_line(self) -> str:
        return json.dumps(
            {
                "kind": "org_purge",
                "org_id": str(self.org_id),
                "purged_at": self.purged_at.astimezone(UTC).isoformat(),
            },
            separators=(",", ":"),
        )


def journal_file(directory: Path, at: datetime) -> Path:
    return directory / f"{at.astimezone(UTC):%Y-%m}.jsonl"


def append(directory: Path, entry: JournalEntry | OrgPurgeEntry) -> Path:
    """Append the entry and force it to disk. Raises JournalError on any failure."""
    at = entry.erased_at if isinstance(entry, JournalEntry) else entry.purged_at
    path = journal_file(directory, at)
    try:
        directory.mkdir(parents=True, exist_ok=True)
        data = (entry.to_line() + "\n").encode()
        # 0640, not 0600: the backup user reads the directory through a default ACL set
        # at provisioning (docs/security/gdpr.md), and a new file's ACL mask is its mode's
        # group bits, so 0600 would leave crm-backup nothing and fail every backup run. The
        # group is the app's own (no other members); the service's UMask makes it 0600
        # where there is no ACL.
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, JOURNAL_FILE_MODE)
        try:
            written = os.write(fd, data)
            if written != len(data):
                raise OSError("short write")
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError as error:
        raise JournalError(type(error).__name__) from error
    return path


def _parse(line: str) -> JournalEntry | OrgPurgeEntry | None:
    try:
        raw = json.loads(line)
        if raw.get("kind") == "org_purge":
            return OrgPurgeEntry(
                org_id=UUID(raw["org_id"]), purged_at=datetime.fromisoformat(raw["purged_at"])
            )
        return JournalEntry(
            erasure_id=UUID(raw["erasure_id"]),
            org_id=UUID(raw["org_id"]),
            contact_id=UUID(raw["contact_id"]),
            email_hashes=tuple(str(value) for value in raw.get("email_hashes", [])),
            erased_at=datetime.fromisoformat(raw["erased_at"]),
            suppress=raw.get("suppress", True) is not False,
        )
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


def _entries(directory: Path) -> Iterator[JournalEntry | OrgPurgeEntry]:
    if not directory.is_dir():
        return
    for path in sorted(directory.glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            entry = _parse(line) if line.strip() else None
            if entry is not None:
                yield entry


def read(directory: Path, since: datetime | None = None) -> Iterator[JournalEntry]:
    """Every erasure at or after `since`, oldest file first. A line that cannot be read (a
    write cut short by a crash) is skipped; `damaged_lines` counts them."""
    for entry in _entries(directory):
        if isinstance(entry, JournalEntry) and (since is None or entry.erased_at >= since):
            yield entry


def read_org_purges(directory: Path, since: datetime | None = None) -> Iterator[OrgPurgeEntry]:
    """Every organization purge (#118) at or after `since`."""
    for entry in _entries(directory):
        if isinstance(entry, OrgPurgeEntry) and (since is None or entry.purged_at >= since):
            yield entry


def damaged_lines(directory: Path) -> int:
    if not directory.is_dir():
        return 0
    count = 0
    for path in sorted(directory.glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip() and _parse(line) is None:
                count += 1
    return count


def entry_for(
    erasure_id: UUID,
    org_id: UUID,
    contact_id: UUID,
    email_hashes: Sequence[str],
    erased_at: datetime,
    *,
    suppress: bool = True,
) -> JournalEntry:
    return JournalEntry(
        erasure_id, org_id, contact_id, tuple(email_hashes), erased_at, suppress=suppress
    )
