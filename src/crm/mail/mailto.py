"""`mailto:` links (RFC 6068) for a prepared email (#74): the fallback for members whose
mail client is not Outlook on the web. Plain text only; the person's own mail client
opens the link and they press Send themselves (R1).

Every value is percent-encoded as UTF-8, line breaks as `%0D%0A`. Mail clients and
browsers cut long links, so a link over 1 800 characters is not built: the UI then offers
the .eml file or the copyable text instead.
"""

from collections.abc import Sequence
from urllib.parse import quote

MAX_LENGTH = 1800


def _value(text: str) -> str:
    return quote(text, safe="")


def _address(address: str) -> str:
    # "@" stays readable; "+", "&", "?" and "," in an address are encoded.
    return quote(address, safe="@")


def _crlf(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")


def build_mailto(to: Sequence[str], cc: Sequence[str], subject: str, body: str) -> str | None:
    """The link, or None when it would be longer than `MAX_LENGTH` characters."""
    fields = []
    if cc:
        fields.append("cc=" + "%2C".join(_address(a) for a in cc))
    fields.append("subject=" + _value(subject))
    fields.append("body=" + _value(_crlf(body)))
    link = "mailto:" + ",".join(_address(a) for a in to) + "?" + "&".join(fields)
    return link if len(link) <= MAX_LENGTH else None
