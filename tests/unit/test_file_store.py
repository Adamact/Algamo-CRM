"""The file store under CRM_FILES_DIR (#122): atomic writes, key checks, modes that let the
backup user's ACL take effect, and the erasure journal's mode (security review 2026-12-12)."""

import os
import stat
import sys
import uuid
from pathlib import Path

import pytest

from crm.gdpr.journal import JOURNAL_FILE_MODE
from crm.storage.files import FileStore, InvalidStorageKey

ORG, QUOTE, FILE = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
KEY = f"{ORG}/quotes/{QUOTE}/{FILE}.pdf.enc"


def test_write_read_delete(tmp_path: Path) -> None:
    store = FileStore(tmp_path)
    store.write(KEY, b"krypterat")
    assert store.read(KEY) == b"krypterat"
    store.write(KEY, b"nytt")
    assert store.read(KEY) == b"nytt"
    # No temporary file is left behind.
    assert [f.key for f in store.files(str(ORG))] == [KEY]
    assert store.delete(KEY) is True
    assert store.delete(KEY) is False
    store.prune_empty_dirs(str(ORG))
    assert store.top_level() == []


@pytest.mark.parametrize(
    "key",
    [
        "../etc/passwd",
        f"{ORG}/quotes/{QUOTE}/../../{FILE}.pdf.enc",
        f"/{ORG}/quotes/{QUOTE}/{FILE}.pdf.enc",
        f"{ORG}\\quotes\\{QUOTE}\\{FILE}.pdf.enc",
        f"{ORG}/QUOTES/{QUOTE}/{FILE}.pdf.enc",
        "",
    ],
)
def test_only_storage_keys_reach_the_disk(tmp_path: Path, key: str) -> None:
    store = FileStore(tmp_path)
    with pytest.raises(InvalidStorageKey):
        store.write(key, b"x")
    with pytest.raises(InvalidStorageKey):
        store.read(key)


def test_remove_path_stays_inside_the_store(tmp_path: Path) -> None:
    outside = tmp_path / "utanfor.txt"
    outside.write_bytes(b"x")
    store = FileStore(tmp_path / "files")
    with pytest.raises(InvalidStorageKey):
        store.remove_path("../utanfor.txt")
    assert outside.exists()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes")
def test_modes_leave_room_for_the_backup_users_acl(tmp_path: Path) -> None:
    previous = os.umask(0)
    try:
        store = FileStore(tmp_path)
        store.write(KEY, b"x")
    finally:
        os.umask(previous)
    path = tmp_path.joinpath(*KEY.split("/"))
    # Group read is the ACL mask a default ACL entry for crm-backup needs; never world.
    assert stat.S_IMODE(path.stat().st_mode) == 0o640
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o750


def test_the_erasure_journal_is_written_group_readable() -> None:
    # 0600 gives a default-ACL entry an empty mask: crm-backup could not read the journal.
    assert JOURNAL_FILE_MODE == 0o640
