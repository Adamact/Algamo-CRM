"""The quote's email templates (#121): "Offert" (purpose `quote`, the draft of
"Förbered e-post") and "Påminnelse om offert" (purpose `quote_reminder`, the draft of a
quote's expiry reminder in "Följ upp idag").

Templates are MAIL's (`email_templates`, #72). The choice: the live default of the purpose
in the contact's language, then the organization's (`template_language`); without one the
built-in text below (the same text the defaults are seeded with). The defaults are seeded
for new organizations by the organization-creation hook here and for existing ones by
migration 0056, which repeats the texts in SQL. Neutral text, no real names (R2).

Variables: the usual contact, company, deal and sender ones, plus `{offert.nummer}`,
`{offert.rubrik}` and `{offert.giltig_till}` (crm.mail.templates.variables), filled from
`quote_values`.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from crm.mail.templates.entity import LANGUAGES
from crm.tenant.hooks import on_organization_created
from crm.tenant.tx import Connection

QUOTE = "quote"
REMINDER = "quote_reminder"


@dataclass(frozen=True)
class QuoteTemplate:
    name: str
    purpose: str
    language: str
    subject: str
    body: str


_SV_SIGNATURE = "Vänliga hälsningar\n{avsandare.namn}"
_EN_SIGNATURE = "Best regards,\n{avsandare.namn}"
_DASH = "\N{EN DASH}"

DEFAULT_TEMPLATES: tuple[QuoteTemplate, ...] = (
    QuoteTemplate(
        "Offert",
        QUOTE,
        "sv",
        f"Offert {{offert.nummer}} {_DASH} {{offert.rubrik}}",
        "Hej {kontakt.fornamn},\n\n"
        "Här kommer vår offert {offert.nummer}, {offert.rubrik}. Den gäller till och med "
        "{offert.giltig_till}.\n\nHör gärna av dig om du har frågor.\n\n" + _SV_SIGNATURE,
    ),
    QuoteTemplate(
        "Quote",
        QUOTE,
        "en",
        f"Quote {{offert.nummer}} {_DASH} {{offert.rubrik}}",
        "Hi {kontakt.fornamn},\n\n"
        "Here is our quote {offert.nummer}, {offert.rubrik}. It is valid until "
        "{offert.giltig_till}.\n\nFeel free to get in touch if you have any questions.\n\n"
        + _EN_SIGNATURE,
    ),
    QuoteTemplate(
        "Påminnelse om offert",
        REMINDER,
        "sv",
        "Påminnelse: offert {offert.nummer}",
        "Hej {kontakt.fornamn},\n\n"
        "Jag vill påminna om vår offert {offert.nummer}, som gäller till och med "
        "{offert.giltig_till}. Har du haft möjlighet att titta på den?\n\n" + _SV_SIGNATURE,
    ),
    QuoteTemplate(
        "Quote reminder",
        REMINDER,
        "en",
        "Reminder: quote {offert.nummer}",
        "Hi {kontakt.fornamn},\n\n"
        "I would like to remind you of our quote {offert.nummer}, which is valid until "
        "{offert.giltig_till}. Have you had a chance to look at it?\n\n" + _EN_SIGNATURE,
    ),
)


def template_language(preferred: str | None, org_default: str | None) -> list[str]:
    """The languages to try, in order: the contact's, the organization's, then Swedish
    (the follow-up templates' rule, crm.follow_ups.templates)."""
    found: list[str] = []
    for language in (preferred, org_default, "sv"):
        if language in LANGUAGES and language not in found:
            found.append(language)
    return found


def builtin_template(purpose: str, language: str) -> QuoteTemplate:
    """The seeded text, for an organization that has no live default of the purpose."""
    for template in DEFAULT_TEMPLATES:
        if template.purpose == purpose and template.language == language:
            return template
    return next(t for t in DEFAULT_TEMPLATES if t.purpose == purpose and t.language == "sv")


async def pick_quote_template(
    conn: Connection, org_id: UUID, purpose: str, language: str | None, org_language: str | None
) -> tuple[dict[str, Any] | None, str]:
    """The live default template of `purpose` and the language it is in; (None, language)
    when the organization has none, for `builtin_template`."""
    languages = template_language(language, org_language)
    cur = await conn.execute(
        "select * from email_templates where organization_id = %s and purpose = %s"
        " and is_default and deleted_at is null and language = any(%s)",
        (org_id, purpose, languages),
    )
    found = {row["language"]: dict(row) for row in await cur.fetchall()}
    for lang in languages:
        if lang in found:
            return found[lang], lang
    return None, languages[0]


def quote_values(quote: Mapping[str, Any]) -> dict[str, Any]:
    """`extra["quote"]` for the renderer: what `{offert.*}` resolve from."""
    return {
        "number": quote["quote_number"],
        "title": quote["title"],
        "valid_until": quote["valid_until"],
    }


async def seed_quote_templates(conn: Connection, org_id: UUID) -> int:
    """The four defaults for a new organization, in the caller's transaction. Idempotent:
    a purpose and language that already have a live default are left out."""
    inserted = 0
    for template in DEFAULT_TEMPLATES:
        cur = await conn.execute(
            "insert into email_templates (organization_id, name, purpose, language, subject,"
            " body, is_default)"
            " select %(org)s, %(name)s, %(purpose)s, %(language)s, %(subject)s, %(body)s, true"
            " where not exists (select 1 from email_templates t"
            "   where t.organization_id = %(org)s and t.purpose = %(purpose)s"
            "   and coalesce(t.attempt_number, 0) = 0 and t.language = %(language)s"
            "   and t.is_default and t.deleted_at is null)",
            {
                "org": org_id,
                "name": template.name,
                "purpose": template.purpose,
                "language": template.language,
                "subject": template.subject,
                "body": template.body,
            },
        )
        inserted += cur.rowcount
    return inserted


@on_organization_created
async def _seed(conn: Connection, organization: dict[str, Any], template: str) -> None:
    await seed_quote_templates(conn, organization["id"])
