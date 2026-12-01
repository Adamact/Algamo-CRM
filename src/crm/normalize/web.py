"""Websites and domains (#53): lower case, no protocol, `www.`, path, query or port
(`https://www.exempel.example/kontakt` -> `exempel.example`)."""

import re
from urllib.parse import urlsplit

import idna

from crm.normalize.result import NormalizeResult, error
from crm.normalize.text import clean

_HOST = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)+$")


def normalize_domain(value: str | None) -> NormalizeResult[str]:
    if value is None:
        return NormalizeResult(None)
    text = clean(str(value)).lower()
    if not text:
        return NormalizeResult(None)
    if "@" in text and "://" not in text:
        text = text.rsplit("@", 1)[1]  # an email address: its domain
    if "://" not in text:
        text = "http://" + text
    try:
        host = urlsplit(text).hostname or ""
    except ValueError:
        return error("invalid_domain")
    host = host.rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    try:
        host = idna.encode(host, uts46=True).decode("ascii")
    except idna.IDNAError:
        return error("invalid_domain")
    if not _HOST.match(host):
        return error("invalid_domain")
    return NormalizeResult(host)
