"""Whole-record validation for import, quick-add and merge (#53): the normalizers per
field (names as in the KUN tables: companies #34, people #36, deals #37) and the
required-field rules (`required_missing`)."""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from crm.normalize.amounts import normalize_amount
from crm.normalize.dates import normalize_date
from crm.normalize.email import normalize_email
from crm.normalize.linkedin import normalize_linkedin
from crm.normalize.names import split_full_name, tidy_name
from crm.normalize.org_number import normalize_org_number
from crm.normalize.phone import normalize_phone
from crm.normalize.result import Issue, NormalizeResult
from crm.normalize.text import normalize_text
from crm.normalize.web import normalize_domain

Normalizer = Callable[[Any], NormalizeResult[Any]]


@dataclass
class RecordResult:
    values: dict[str, Any] = field(default_factory=dict)
    # Issues per field; "" for record-level ones (required fields).
    issues: dict[str, list[Issue]] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not any(i.severity == "error" for found in self.issues.values() for i in found)

    def add(self, name: str, issue: Issue) -> None:
        self.issues.setdefault(name, []).append(issue)


def _name(value: Any) -> NormalizeResult[str]:
    result = normalize_text(value, "name")
    return NormalizeResult(tidy_name(result.value), result.issues) if result.value else result


# The import's "Lägg i anteckning" lines (#57), one note per record at commit (#60).
IMPORT_NOTE: dict[str, Normalizer] = {"import_note": lambda v: normalize_text(v, "note")}

COMMON: dict[str, Normalizer] = {
    "phone": normalize_phone,
    "mobile_phone": normalize_phone,
    "linkedin_url": normalize_linkedin,
    "description": lambda v: normalize_text(v, "note"),
    **IMPORT_NOTE,
}
COMPANY: dict[str, Normalizer] = {
    **COMMON,
    "name": lambda v: normalize_text(v, "name"),
    "org_number": normalize_org_number,
    "domain": normalize_domain,
    "website_url": lambda v: normalize_text(v, "text"),
    "city": lambda v: normalize_text(v, "name"),
}
CONTACT: dict[str, Normalizer] = {
    **COMMON,
    "first_name": _name,
    "last_name": _name,
    "job_title": lambda v: normalize_text(v, "title"),
    "email": normalize_email,
}
DEAL: dict[str, Normalizer] = {
    **IMPORT_NOTE,
    "name": lambda v: normalize_text(v, "name"),
    "amount": normalize_amount,
    "expected_close_date": normalize_date,
    "description": lambda v: normalize_text(v, "note"),
}


def _apply(values: dict[str, Any], rules: dict[str, Normalizer]) -> RecordResult:
    result = RecordResult()
    for name, raw in values.items():
        normalizer = rules.get(name, lambda v: normalize_text(v, "text"))
        normalized = normalizer(raw)
        if normalized.value is not None:
            result.values[name] = normalized.value
        for issue in normalized.issues:
            result.add(name, issue)
    return result


def validate_company(values: dict[str, Any]) -> RecordResult:
    result = _apply(values, COMPANY)
    if not result.values.get("name"):
        result.add("name", Issue("required_missing", "error", {"field": "name"}))
    return result


def validate_contact(values: dict[str, Any]) -> RecordResult:
    data = dict(values)
    full = data.pop("full_name", None)
    if full and not (data.get("first_name") or data.get("last_name")):
        split = split_full_name(full)
        data["first_name"], data["last_name"] = split.first, split.last
    result = _apply({k: v for k, v in data.items() if v is not None}, CONTACT)
    if not any(result.values.get(f) for f in ("first_name", "last_name", "email")):
        result.add(
            "",
            Issue(
                "required_missing",
                "error",
                {"fields": ["first_name", "last_name", "full_name", "email"]},
            ),
        )
    return result


def validate_deal(values: dict[str, Any]) -> RecordResult:
    """`amount` ("12 500 kr") becomes the deal's `amount_minor` and `currency` (#37)."""
    result = _apply(values, DEAL)
    money = result.values.pop("amount", None)
    if money is not None:
        result.values["amount_minor"] = money.minor
        result.values["currency"] = money.currency
    has_company_and_stage = bool(values.get("company_id") and values.get("stage_id"))
    if not result.values.get("name") and not has_company_and_stage:
        result.add(
            "", Issue("required_missing", "error", {"fields": ["name", "company_id", "stage_id"]})
        )
    return result
