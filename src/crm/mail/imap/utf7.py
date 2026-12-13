"""IMAP modified UTF-7 (RFC 3501 section 5.1.3): how IMAP servers spell folder names.

    decode("Skr&AOQ-ppost") == "Skräppost"
    encode("Skräppost") == "Skr&AOQ-ppost"

Printable ASCII stands for itself except "&", which is written "&-". Everything else is
UTF-16BE in a modified base64 (`,` instead of `/`, no padding) between "&" and "-".
A malformed name is returned as it came, so a folder is still listed and selectable.
"""

import base64
import binascii

_PRINTABLE = range(0x20, 0x7F)


def _b64_encode(text: str) -> str:
    raw = text.encode("utf-16-be")
    return base64.b64encode(raw).decode("ascii").rstrip("=").replace("/", ",")


def _b64_decode(chunk: str) -> str:
    padded = chunk.replace(",", "/")
    padded += "=" * (-len(padded) % 4)
    return base64.b64decode(padded, validate=True).decode("utf-16-be")


def encode(name: str) -> str:
    """A folder name as the server wants it in LIST, SELECT and APPEND."""
    out: list[str] = []
    pending: list[str] = []

    def flush() -> None:
        if pending:
            out.append("&" + _b64_encode("".join(pending)) + "-")
            pending.clear()

    for char in name:
        if ord(char) in _PRINTABLE:
            flush()
            out.append("&-" if char == "&" else char)
        else:
            pending.append(char)
    flush()
    return "".join(out)


def decode(name: str) -> str:
    """A folder name for people ("Skräppost", "Skickade objekt")."""
    out: list[str] = []
    index = 0
    while index < len(name):
        char = name[index]
        if char != "&":
            out.append(char)
            index += 1
            continue
        end = name.find("-", index + 1)
        if end == -1:
            return name
        chunk = name[index + 1 : end]
        if chunk == "":
            out.append("&")
        else:
            try:
                out.append(_b64_decode(chunk))
            except (binascii.Error, UnicodeDecodeError, ValueError):
                return name
        index = end + 1
    return "".join(out)
