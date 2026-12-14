"""Parse a pasted e-mail signature into contact and company fields (#65).

Pure and deterministic: no I/O, nothing stored, nothing logged. The text only lives in
the request's memory; the API never writes it anywhere unless the user explicitly saves
it as a note.

    result = parse_signature(text)
    result.contact["email"]      # "anna.berg@exempelbygg.test"
    result.check                 # ["company.name"]: fields to "Kontrollera"

Rules (word lists in crm.quick_add.wordlists):
- Quoted replies and disclaimers end the signature; text before the last greeting
  ("Med vänliga hälsningar", "Best regards") is the message, not the signature.
- Lines are split on `|`, `·`, ` - ` and ` - ` so "Anna Berg | VD" gives two parts.
- E-mail, phones (`phonenumbers`, region SE; mobile by number range or a "Mobil" label),
  website and domain (free-mail never), LinkedIn URL (normalized, never fetched).
- Organisationsnummer: `NNNNNN-NNNN` with a valid check digit, or any 10 digits after an
  "Org.nr" label. A value that looks like a personnummer is dropped unless labelled.
- Address: a line with a postal code followed by a city; the line before is the street.
- Company: a part with a legal suffix (AB, Ltd, GmbH …), else the domain's name (to check).
- Title: a part with a title word (VD, Inköpschef, Key Account Manager …).
- Name: the first part of 2-4 capitalised words that is none of the above.
"""

import functools
import re
from dataclasses import dataclass, field
from typing import Any

import phonenumbers

from crm.domain.free_mail_domains import is_free_mail_domain
from crm.domain.org_number import luhn_valid
from crm.normalize.email import normalize_email
from crm.normalize.linkedin import normalize_linkedin
from crm.normalize.names import tidy_name
from crm.normalize.personal_id import looks_like_personal_id
from crm.normalize.phone import is_swedish_mobile
from crm.normalize.web import normalize_domain
from crm.quick_add import wordlists as words

MAX_LENGTH = 20 * 1024
# No signature line is longer. Several patterns below backtrack quadratically on long
# runs without a match, so every line is cut to this length before any regex sees it
# (security review 2026-12-06, finding 4).
MAX_LINE_LENGTH = 300

# The lookbehinds start a match only where a token starts, which keeps both linear.
_EMAIL = re.compile(r"(?<![\w.+'-])[\w.+'-]+@[\w-]+(?:\.[\w-]+)+", re.UNICODE)
_URL = re.compile(
    r"(?<![\w.-])(?:https?://)?(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}(?:/[^\s|]*)?",
    re.I,
)
_LINKEDIN = re.compile(r"(?:https?://)?(?:[a-z]{1,3}\.)?linkedin\.com/[^\s|<>]+", re.I)
_ORG_DASHED = re.compile(r"(?<!\d)(?:(?:16|19|20)?)(\d{6})-(\d{4})(?!\d)")
_TEN_DIGITS = re.compile(r"(?<!\d)(\d{6})[- ]?(\d{4})(?!\d)")
_POSTAL = re.compile(r"(?:^|\s|,)(?:SE-?\s*)?(\d{3}) ?(\d{2})\s+([A-ZÅÄÖ][\wÅÄÖåäöéü\- ]{1,40})$")
# Separators within a line: |, middle dots, an en or em dash, a spaced hyphen.
_EN, _EM = chr(0x2013), chr(0x2014)
# No leading `\s*`: parts are stripped anyway, and it made the split quadratic.
_SPLIT = re.compile(r"(?:\||·|•| " + _EN + " | " + _EM + r" | - )\s*")
_APOSTROPHES = "'" + chr(0x2019)
_NAME_WORD = re.compile(
    rf"^[A-ZÅÄÖÉÜ][a-zåäöéüA-ZÅÄÖ{_APOSTROPHES}]+(?:-[A-ZÅÄÖ][a-zåäöéü{_APOSTROPHES}]+)?$"
)
_PARTICLE = {"af", "von", "van", "de", "der", "den", "la", "du"}


@dataclass
class ParseResult:
    contact: dict[str, Any] = field(default_factory=dict)
    company: dict[str, Any] = field(default_factory=dict)
    # "contact.job_title", "company.name": shown as "Kontrollera" in the form.
    check: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {"contact": self.contact, "company": self.company, "check": self.check}


def _is_linkedin_host(host: str) -> bool:
    """linkedin.com or a subdomain of it (www., se., m.), by the parsed host only."""
    host = host.lower().rstrip(".")
    return host == "linkedin.com" or host.endswith(".linkedin.com")


def _starts(line: str, markers: tuple[str, ...]) -> bool:
    low = line.lower().strip()
    return any(low.startswith(m) for m in markers)


def _is_greeting(line: str) -> bool:
    text = re.sub(r"[^\wåäöÅÄÖ/ ]", "", line).strip().lower()
    return bool(text) and any(text == g or text.startswith(g + " ") for g in words.GREETINGS)


def signature_lines(text: str) -> list[str]:
    """The lines that belong to the signature, in order."""
    kept: list[str] = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw.strip()[:MAX_LINE_LENGTH].strip()  # also strips no-break spaces
        if line.startswith(">"):
            continue
        if _starts(line, words.QUOTE_MARKERS) or _starts(line, words.DISCLAIMER_MARKERS):
            break
        kept.append(line)
    greetings = [i for i, line in enumerate(kept) if _is_greeting(line)]
    if greetings:
        kept = kept[greetings[-1] + 1 :]
    return [line for line in kept if line and not set(line) <= set("-_=*~ ")]


def _parts(lines: list[str]) -> list[tuple[int, str]]:
    found = []
    for index, line in enumerate(lines):
        for part in _SPLIT.split(line):
            part = part.strip().strip(" ,;")
            if part:
                found.append((index, part))
    return found


@functools.cache
def word_pattern(candidates: tuple[str, ...]) -> re.Pattern[str]:
    """One compiled pattern that finds any of `candidates` as a whole word (not inside a
    longer word, å, ä and ö included). It finds a match exactly when one of the words
    would on its own: an alternative that fails the lookahead backtracks to the next.
    Built once per word list (#388). A pattern per word and call cost a 20 KB signature
    600,000 searches."""
    alternation = "|".join(re.escape(w) for w in sorted(candidates, key=len, reverse=True))
    return re.compile(rf"(?<![\wåäö])(?:{alternation})(?![\wåäö])")


def _has_word(text: str, candidates: tuple[str, ...]) -> bool:
    return word_pattern(candidates).search(f" {text.lower()} ") is not None


# "(publ)" and the like are matched anywhere, ignoring case; the other suffixes ("AB",
# "Ltd") as whole words, with case (so "ab" in a name is no suffix).
_BRACKETED_SUFFIXES = tuple(s.lower() for s in words.COMPANY_SUFFIXES if s.startswith("("))
_WORD_SUFFIXES = tuple(s for s in words.COMPANY_SUFFIXES if not s.startswith("("))


def _company_suffix(part: str) -> bool:
    low = part.lower()
    if any(suffix in low for suffix in _BRACKETED_SUFFIXES):
        return True
    return word_pattern(_WORD_SUFFIXES).search(part) is not None


def _looks_like_name(part: str) -> bool:
    if any(ch.isdigit() for ch in part) or "@" in part or "/" in part or "." in part:
        return False
    tokens = part.split()
    if not 2 <= len(tokens) <= 4:
        return False
    return all(_NAME_WORD.match(t) or t.lower() in _PARTICLE for t in tokens)


def _split_name(text: str) -> tuple[str, str]:
    tokens = text.split()
    start = next(
        (i for i, t in enumerate(tokens[1:], start=1) if t.lower() in _PARTICLE), len(tokens) - 1
    )
    return " ".join(tokens[:start]), " ".join(tokens[start:])


def parse_signature(text: str) -> ParseResult:
    result = ParseResult()
    lines = signature_lines(text[:MAX_LENGTH])
    used: set[str] = set()

    # E-mail
    for line in lines:
        for match in _EMAIL.finditer(line):
            normalized = normalize_email(match.group(0).strip(".,;:"))
            if normalized.value and normalized.ok:
                result.contact.setdefault("email", normalized.value)
        if "email" in result.contact:
            break

    # LinkedIn
    for line in lines:
        match = _LINKEDIN.search(line)
        if match:
            url = normalize_linkedin(match.group(0))
            if url.value and url.ok:
                key = "linkedin_url" if "/company/" not in url.value else "company_linkedin_url"
                if key == "linkedin_url":
                    result.contact.setdefault("linkedin_url", url.value)
                else:
                    result.company.setdefault("linkedin_url", url.value)

    # Phones
    for line in lines:
        labelled_mobile = _has_word(line, words.MOBILE_LABELS)
        for match in phonenumbers.PhoneNumberMatcher(line, "SE"):
            e164 = phonenumbers.format_number(match.number, phonenumbers.PhoneNumberFormat.E164)
            mobile = labelled_mobile or is_swedish_mobile(e164)
            key = "mobile_phone" if mobile else "phone"
            if key not in result.contact:
                result.contact[key] = e164
                used.add(match.raw_string)

    # Organisationsnummer
    for line in lines:
        labelled = _has_word(line, words.ORG_NUMBER_LABELS)
        pattern = _TEN_DIGITS if labelled else _ORG_DASHED
        for match in pattern.finditer(line):
            if any(match.group(0) in raw or raw in match.group(0) for raw in used):
                continue
            digits = match.group(1) + match.group(2)
            if not luhn_valid(digits):
                continue
            if looks_like_personal_id(f"{match.group(1)}-{match.group(2)}") and not labelled:
                continue
            result.company.setdefault("org_number", f"{digits[:6]}-{digits[6:]}")
        if "org_number" in result.company:
            break

    # Website and domain (free-mail never)
    email_domain = result.contact.get("email", "").partition("@")[2]
    for line in lines:
        if "@" in line and not re.search(r"(?:www\.|https?://)", line):
            continue
        for match in _URL.finditer(line):
            raw = match.group(0)
            if "@" in raw:
                continue
            domain = normalize_domain(raw)
            if not domain.value or not domain.ok or _is_linkedin_host(domain.value):
                continue
            if not is_free_mail_domain(domain.value):
                result.company.setdefault("domain", domain.value)
                url = raw if raw.lower().startswith("http") else f"https://{raw}"
                result.company.setdefault("website_url", url.rstrip("/"))
    if "domain" not in result.company and email_domain and not is_free_mail_domain(email_domain):
        result.company["domain"] = email_domain

    # Address
    for index, line in enumerate(lines):
        match = _POSTAL.search(line)
        if match and "@" not in line:
            result.company.setdefault("postal_code", f"{match.group(1)} {match.group(2)}")
            result.company.setdefault("city", match.group(3).strip())
            before = line[: match.start()].strip(" ,")
            street = before or (lines[index - 1] if index > 0 else "")
            if (
                street
                and any(c.isdigit() for c in street)
                and "@" not in street
                and (not any(c in street for c in "+()") or before)
            ):
                result.company.setdefault("address_line1", street.strip(" ,"))
            break

    # Company, title and name from the text parts.
    parts = _parts(lines)
    for _, part in parts:
        if "name" not in result.company and _company_suffix(part) and "@" not in part:
            result.company["name"] = part
    for _, part in parts:
        if part == result.company.get("name"):
            continue
        if (
            "job_title" not in result.contact
            and _has_word(part, words.TITLE_WORDS)
            and "@" not in part
            and not any(ch.isdigit() for ch in part)
            and len(part) <= 80
        ):
            result.contact["job_title"] = part
    for _, part in parts:
        if part in (result.company.get("name"), result.contact.get("job_title")):
            continue
        if _is_greeting(part) or _company_suffix(part) or _has_word(part, words.TITLE_WORDS):
            continue
        if _looks_like_name(part):
            first, last = _split_name(tidy_name(part))
            result.contact["first_name"], result.contact["last_name"] = first, last
            break

    # A company name from the domain when no line had a legal suffix: to check.
    if "name" not in result.company and result.company.get("domain"):
        label = result.company["domain"].split(".")[0]
        result.company["name"] = label.replace("-", " ").title()
        result.check.append("company.name")
    if "first_name" not in result.contact and result.contact.get("email"):
        local = result.contact["email"].split("@")[0]
        bits = [b for b in re.split(r"[._-]", local) if b.isalpha()]
        if len(bits) >= 2:
            result.contact["first_name"] = bits[0].title()
            result.contact["last_name"] = bits[-1].title()
            result.check += ["contact.first_name", "contact.last_name"]
    return result
