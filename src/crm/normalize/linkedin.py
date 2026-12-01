"""LinkedIn profile and company URLs (#53): `linkedin.com/in/<slug>` with `www.`, country
subdomains (`se.`), `m.`, trailing slash, query strings and percent-encoding ->
`https://www.linkedin.com/in/<slug>`; `/company/<slug>` likewise. Never fetches."""

import re
from urllib.parse import quote, unquote, urlsplit

from crm.normalize.result import NormalizeResult, error
from crm.normalize.text import clean

_HOST = re.compile(r"^(?:[a-z]{2,3}\.|www\.|m\.)?linkedin\.com$")
_PATH = re.compile(r"^/(in|company)/([^/]+)")


def normalize_linkedin(value: str | None) -> NormalizeResult[str]:
    if value is None:
        return NormalizeResult(None)
    text = clean(str(value))
    if not text:
        return NormalizeResult(None)
    if "://" not in text:
        text = "https://" + text
    try:
        parts = urlsplit(text)
    except ValueError:  # e.g. an unbalanced [ (IPv6 syntax)
        return error("invalid_linkedin_url")
    host = (parts.hostname or "").lower()
    match = _PATH.match(parts.path)
    if not _HOST.match(host) or not match:
        return error("invalid_linkedin_url")
    kind, slug = match.group(1), unquote(match.group(2)).strip()
    if not slug:
        return error("invalid_linkedin_url")
    return NormalizeResult(f"https://www.linkedin.com/{kind}/{quote(slug, safe='-_.~')}")
