"""A zip archive written to a non-seekable sink and handed out piece by piece.

`zipfile` writes to a stream it cannot seek with data descriptors after each member, so
the archive can be streamed while it is built: write a member, then `drain()` the bytes
written so far into the response. Nothing goes to disk.

    sink = ZipSink()
    with zipfile.ZipFile(sink, "w", zipfile.ZIP_DEFLATED) as archive:
        with archive.open("a.csv", "w", force_zip64=True) as member:
            member.write(b"...")
            yield sink.drain()
    yield sink.drain()
"""

import io


class ZipSink(io.RawIOBase):
    """Collects what `zipfile` writes; `tell()` counts every byte, seeking is refused."""

    def __init__(self) -> None:
        super().__init__()
        self._buffer = bytearray()
        self._position = 0

    def writable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return False

    def write(self, data: bytes | bytearray | memoryview) -> int:  # type: ignore[override]
        chunk = bytes(data)
        self._buffer += chunk
        self._position += len(chunk)
        return len(chunk)

    def tell(self) -> int:
        return self._position

    def seek(self, offset: int, whence: int = 0) -> int:
        raise io.UnsupportedOperation("the zip sink cannot seek")

    def drain(self) -> bytes:
        """The bytes written since the last drain."""
        data = bytes(self._buffer)
        self._buffer.clear()
        return data
