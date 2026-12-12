"""Files on the CRM server's own disk (#122, R6): never in the web root, never served by
nginx, only through the API after the organization and permission checks.

`FileStore(root)` keeps opaque blobs under relative keys such as
`{organization_id}/quotes/{quote_id}/{attachment_id}.pdf.enc`. The callers encrypt before
writing (crm.attachments.crypto), so what is on disk, and so in the backups, is ciphertext.

- Writes are atomic: a temporary file in the same directory, fsync, then `os.replace`, so a
  reader never sees half a file and a crash leaves at most a temporary file behind.
- Directories are requested 0750 and files 0640. The service's UMask (0077) makes that
  0700/0600 where there is no ACL. On the server the store's root has a default ACL for
  crm-backup (provision.sh), and a new file's ACL mask is its mode's group bits: 0600
  would leave the backup user nothing.
- A key is checked against `KEY_RE` before it touches the file system: no `..`, no
  absolute paths, no separators other than `/`.
"""

import contextlib
import os
import re
import secrets
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

KEY_RE = re.compile(r"^[0-9a-f-]{36}(?:/[a-z]+/[0-9a-f-]{36})?/[0-9a-f-]{36}\.[a-z.]+$")
TEMP_PREFIX = ".tmp-"


class InvalidStorageKey(ValueError):
    """A key that does not have the storage key shape."""


@dataclass(frozen=True)
class StoredFile:
    key: str
    modified_at: float


class FileStore:
    def __init__(self, root: Path) -> None:
        self.root = root

    def _path(self, key: str) -> Path:
        if not KEY_RE.fullmatch(key):
            raise InvalidStorageKey("not a storage key")
        return self.root.joinpath(*key.split("/"))

    def _ensure_dirs(self, path: Path) -> None:
        missing = []
        current = path
        while not current.exists():
            missing.append(current)
            current = current.parent
        for directory in reversed(missing):
            directory.mkdir(mode=0o750, exist_ok=True)

    def write(self, key: str, data: bytes) -> None:
        path = self._path(key)
        self._ensure_dirs(path.parent)
        temp = path.parent / f"{TEMP_PREFIX}{secrets.token_hex(8)}"
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o640)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp, path)
        except BaseException:
            temp.unlink(missing_ok=True)
            raise

    def read(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def delete(self, key: str) -> bool:
        """Delete the file; False if it was not there."""
        try:
            self._path(key).unlink()
        except FileNotFoundError:
            return False
        return True

    def files(self, prefix: str) -> Iterator[StoredFile]:
        """Every stored file under a top-level directory (an organization id), temporary
        files included (their key does not match KEY_RE; the sweep removes old ones)."""
        base = self.root / prefix
        if not base.is_dir():
            return
        for path in base.rglob("*"):
            if path.is_file():
                relative = path.relative_to(self.root).as_posix()
                yield StoredFile(relative, path.stat().st_mtime)

    def remove_path(self, relative: str) -> None:
        """Delete a file found by `files` (a temporary file has no valid key)."""
        path = (self.root / relative).resolve()
        if self.root.resolve() not in path.parents:
            raise InvalidStorageKey("outside the store")
        path.unlink(missing_ok=True)

    def prune_empty_dirs(self, prefix: str) -> None:
        base = self.root / prefix
        if not base.is_dir():
            return
        for directory in sorted((p for p in base.rglob("*") if p.is_dir()), reverse=True):
            with contextlib.suppress(OSError):
                directory.rmdir()
        with contextlib.suppress(OSError):
            base.rmdir()

    def top_level(self) -> list[str]:
        if not self.root.is_dir():
            return []
        return sorted(p.name for p in self.root.iterdir() if p.is_dir())
