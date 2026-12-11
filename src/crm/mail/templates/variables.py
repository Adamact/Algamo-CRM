"""The template variable registry (#72): `{kontakt.fornamn}`, `{foretag.namn}`, ...

Keys are language-neutral ASCII; the UI shows Swedish or English labels. Other epics add
variables with `register_variable` (#112: the privacy notice link); the follow-up ones
(#92: last outreach date and subject, attempt number) and the quote's (#121: number, title,
valid until) are at the end of this module. A
resolver takes the loaded `TemplateValues` and returns the value or None (missing); it
does no I/O, so rendering stays pure.

The privacy notice link (#112) is the one key without a dot: `{integritetslänk}`, as the
org's users know it from GDPR texts.

Syntax in a subject or body:

    {kontakt.fornamn}          the value, or empty (listed as missing)
    {kontakt.fornamn|där}      the value, or "där"
    { kontakt.fornamn }        whitespace inside the braces is fine
    {{ and }}                  a literal { and }
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any

Resolver = Callable[["TemplateValues"], str | None]


@dataclass(frozen=True)
class TemplateValues:
    """What a draft is about, loaded before rendering. Missing parts are None."""

    contact: dict[str, Any] | None = None
    company: dict[str, Any] | None = None
    deal: dict[str, Any] | None = None
    sender: dict[str, Any] | None = None
    organization: dict[str, Any] | None = None
    # Values other epics add for their own variables (#92, #112).
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Variable:
    key: str
    label_sv: str
    label_en: str
    resolve: Resolver


# The en dash of the menu labels ("Kontakt - förnamn").
DASH = chr(0x2013)
_KEY = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")
# Keys registered with `standalone=True`: one lower-case Swedish word.
_STANDALONE_KEY = re.compile(r"^[a-zåäö]+$")
_VARIABLES: dict[str, Variable] = {}


def register_variable(
    key: str, label_sv: str, label_en: str, resolver: Resolver, *, standalone: bool = False
) -> Variable:
    if not (_STANDALONE_KEY if standalone else _KEY).fullmatch(key):
        raise ValueError(f"variable keys are dotted lower-case ASCII: {key!r}")
    if key in _VARIABLES:
        raise ValueError(f"variable {key!r} is already registered")
    variable = Variable(key, label_sv, label_en, resolver)
    _VARIABLES[key] = variable
    return variable


def unregister_variable(key: str) -> None:
    """For tests."""
    _VARIABLES.pop(key, None)


def variables() -> dict[str, Variable]:
    return dict(_VARIABLES)


def catalog() -> list[dict[str, str]]:
    """The **Infoga variabel** menu: key and labels, in registration order."""
    return [
        {"key": v.key, "label_sv": v.label_sv, "label_en": v.label_en} for v in _VARIABLES.values()
    ]


def _text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _get(part: dict[str, Any] | None, *names: str) -> str | None:
    if part is None:
        return None
    for name in names:
        value = _text(part.get(name))
        if value is not None:
            return value
    return None


def _full_name(part: dict[str, Any] | None) -> str | None:
    if part is None:
        return None
    named = " ".join(filter(None, (_get(part, "first_name"), _get(part, "last_name"))))
    return named or _get(part, "name", "display_name")


def _first_name(part: dict[str, Any] | None) -> str | None:
    first = _get(part, "first_name")
    if first or part is None:
        return first
    full = _get(part, "name", "display_name")
    return full.split(" ", 1)[0] if full else None


register_variable(
    "kontakt.fornamn",
    f"Kontakt {DASH} förnamn",
    f"Contact {DASH} first name",
    lambda v: _get(v.contact, "first_name"),
)
register_variable(
    "kontakt.efternamn",
    f"Kontakt {DASH} efternamn",
    f"Contact {DASH} last name",
    lambda v: _get(v.contact, "last_name"),
)
register_variable(
    "kontakt.namn", f"Kontakt {DASH} namn", f"Contact {DASH} name", lambda v: _full_name(v.contact)
)
register_variable(
    "kontakt.titel",
    f"Kontakt {DASH} titel",
    f"Contact {DASH} job title",
    lambda v: _get(v.contact, "job_title", "title"),
)
register_variable(
    "foretag.namn",
    f"Företag {DASH} namn",
    f"Company {DASH} name",
    lambda v: _get(v.company, "name"),
)
register_variable(
    "affar.namn", f"Affär {DASH} namn", f"Deal {DASH} name", lambda v: _get(v.deal, "name")
)
register_variable(
    "avsandare.fornamn",
    f"Avsändare {DASH} förnamn",
    f"Sender {DASH} first name",
    lambda v: _first_name(v.sender),
)
register_variable(
    "avsandare.namn",
    f"Avsändare {DASH} namn",
    f"Sender {DASH} name",
    lambda v: _full_name(v.sender),
)
register_variable(
    "organisation.namn",
    f"Organisation {DASH} namn",
    f"Organization {DASH} name",
    lambda v: _get(v.organization, "name"),
)
# The organization's privacy notice (#112, GDPR art. 14): Inställningar → Integritet.
# `organization` carries `privacy_notice_url` when the organization has set one.
PRIVACY_LINK = "integritetslänk"
register_variable(
    PRIVACY_LINK,
    f"Organisation {DASH} länk till integritetsmeddelande",
    f"Organization {DASH} privacy notice link",
    lambda v: _get(v.organization, "privacy_notice_url"),
    standalone=True,
)


# --- follow-ups (#92) ---------------------------------------------------------------------
# `extra` carries `last_outreach_date` (a date in the organization's time zone),
# `last_outreach_subject`, `attempt` and `language` (the template's, for the month name).

MONTHS = {
    "sv": (
        "januari",
        "februari",
        "mars",
        "april",
        "maj",
        "juni",
        "juli",
        "augusti",
        "september",
        "oktober",
        "november",
        "december",
    ),
    "en": (
        "January",
        "February",
        "March",
        "April",
        "May",
        "June",
        "July",
        "August",
        "September",
        "October",
        "November",
        "December",
    ),
}


def format_day(day: date, language: str) -> str:
    """The day as "24 november" (sv) or "24 November" (en)."""
    months = MONTHS.get(language, MONTHS["sv"])
    return f"{day.day} {months[day.month - 1]}"


def _last_outreach_date(values: TemplateValues) -> str | None:
    day = values.extra.get("last_outreach_date")
    if not isinstance(day, date):
        return None
    return format_day(day, str(values.extra.get("language") or "sv"))


def _attempt(values: TemplateValues) -> str | None:
    attempt = values.extra.get("attempt")
    if isinstance(attempt, bool) or not isinstance(attempt, int):
        return None
    return str(attempt)


register_variable(
    "uppfoljning.senaste_utskick_datum",
    f"Uppföljning {DASH} senaste utskickets datum",
    f"Follow-up {DASH} last outreach date",
    _last_outreach_date,
)
register_variable(
    "uppfoljning.senaste_utskick_amne",
    f"Uppföljning {DASH} senaste utskickets ämne",
    f"Follow-up {DASH} last outreach subject",
    lambda v: _text(v.extra.get("last_outreach_subject")),
)
register_variable(
    "uppfoljning.forsok",
    f"Uppföljning {DASH} försök",
    f"Follow-up {DASH} attempt",
    _attempt,
)


# --- offerter (#121) ----------------------------------------------------------------------
# `extra["quote"]` carries the quote: `number`, `title` and `valid_until` (a date).


def _quote(values: TemplateValues, name: str) -> str | None:
    quote = values.extra.get("quote")
    return _get(quote, name) if isinstance(quote, dict) else None


def _quote_valid_until(values: TemplateValues) -> str | None:
    quote = values.extra.get("quote")
    day = quote.get("valid_until") if isinstance(quote, dict) else None
    if not isinstance(day, date):
        return None
    return f"{format_day(day, str(values.extra.get('language') or 'sv'))} {day.year}"


register_variable(
    "offert.nummer",
    f"Offert {DASH} nummer",
    f"Quote {DASH} number",
    lambda v: _quote(v, "number"),
)
register_variable(
    "offert.rubrik",
    f"Offert {DASH} rubrik",
    f"Quote {DASH} title",
    lambda v: _quote(v, "title"),
)
register_variable(
    "offert.giltig_till",
    f"Offert {DASH} giltig till",
    f"Quote {DASH} valid until",
    _quote_valid_until,
)


def _distance(a: str, b: str) -> int:
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb)))
        previous = current
    return previous[-1]


def suggest(key: str) -> str | None:
    """The closest registered key ("Menade du {kontakt.fornamn}?"), if any is close."""
    best = min(_VARIABLES, key=lambda known: _distance(key, known), default=None)
    if best is None or _distance(key, best) > max(3, len(key) // 3):
        return None
    return best
