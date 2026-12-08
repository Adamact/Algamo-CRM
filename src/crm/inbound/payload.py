"""The JSON body of an inbound form submission (#123).

Unknown fields are ignored, so the website can send more than the CRM uses. Validation
errors name fields only, never values (`field_names`). `lead_source` takes any short text:
the six known values map to the "Källa" options, anything else to "Annat" with the raw
value kept in the note.
"""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from crm.core.errors import ApiError

# The website's values, in the order of its form; the same keys as the "Källa" options of
# the sales template (crm.kunder.company_entity.LEAD_SOURCE).
LEAD_SOURCES = (
    "google_search",
    "ai_assistant",
    "fortnox_marketplace",
    "linkedin",
    "referral",
    "other",
)
UNKNOWN_LEAD_SOURCE = "other"


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


class Utm(_Model):
    source: str | None = Field(default=None, max_length=200)
    medium: str | None = Field(default=None, max_length=200)
    campaign: str | None = Field(default=None, max_length=200)


class Consent(_Model):
    given: bool | None = None
    text_version: str | None = Field(default=None, max_length=100)


class InboundPayload(_Model):
    submission_id: str = Field(min_length=1, max_length=200)
    submitted_at: datetime | None = None
    name: str | None = Field(default=None, max_length=200)
    email: str = Field(min_length=3, max_length=320)
    phone: str | None = Field(default=None, max_length=50)
    company: str | None = Field(default=None, max_length=200)
    org_number: str | None = Field(default=None, max_length=20)
    invoices_per_month: str | None = Field(default=None, max_length=50)
    lead_source: str | None = Field(default=None, max_length=63)
    message: str | None = Field(default=None, max_length=5000)
    page_url: str | None = Field(default=None, max_length=500)
    utm: Utm | None = None
    consent: Consent | None = None

    @field_validator("email")
    @classmethod
    def _email(cls, value: str) -> str:
        from crm.kunder.people import clean_email

        try:
            return clean_email(value)
        except ApiError:
            raise ValueError("invalid email") from None

    @field_validator("submitted_at")
    @classmethod
    def _aware(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("submitted_at needs a time zone")
        return value

    @property
    def lead_source_key(self) -> str:
        """The "Källa" option key: a known value, else "other"."""
        return self.lead_source if self.lead_source in LEAD_SOURCES else UNKNOWN_LEAD_SOURCE

    @property
    def unknown_lead_source(self) -> str | None:
        """The raw value when it is not one of the six (kept in the note)."""
        if self.lead_source and self.lead_source not in LEAD_SOURCES:
            return self.lead_source
        return None


def field_names(error: ValidationError) -> list[str]:
    """`["email", "utm.source"]`: where the body is wrong, without its values."""
    names = []
    for item in error.errors():
        loc = ".".join(str(part) for part in item["loc"]) or "body"
        if loc not in names:
            names.append(loc)
    return names


def parse_payload(raw: Any) -> InboundPayload:
    """The validated payload, or 422 `invalid_payload` with the field names only."""
    if not isinstance(raw, dict):
        raise ApiError(422, "invalid_payload", details={"fields": ["body"]})
    try:
        return InboundPayload.model_validate(raw)
    except ValidationError as error:
        raise ApiError(422, "invalid_payload", details={"fields": field_names(error)}) from None
