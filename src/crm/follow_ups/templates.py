"""Follow-up templates (#92): which template a follow-up's draft uses, and the six
defaults every organization starts with.

Templates are MAIL's (`email_templates`, #72) with `purpose = 'follow_up'`; a template
for one attempt has `attempt_number` 1 to 10, one for every attempt has null.

    template = await pick_follow_up_template(conn, org_id, attempt, language)

The choice, first match wins:

1. the contact's language (the caller passes `people.preferred_language`), then the
   organization's default language (`organizations.default_locale`);
2. within a language: the default for this attempt, then the default for every attempt
   (`attempt_number` null), then the default of the closest earlier attempt (attempt 4
   of an organization that allows five uses "Sista uppföljning" of attempt 3).

None when the organization has no follow-up default at all; the draft then uses the
built-in text of `builtin_template` (the same text the defaults are seeded with).

The defaults are seeded for new organizations by the organization-creation hook
(crm.follow_ups.entities) and for existing ones by migration 0052, which repeats the
texts below in SQL. Neutral text with no real names or addresses (R2).
"""

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from crm.mail.templates.entity import LANGUAGES
from crm.tenant.tx import Connection

PURPOSE = "follow_up"
DEFAULT_LANGUAGE = "sv"


@dataclass(frozen=True)
class DefaultTemplate:
    name: str
    attempt_number: int
    language: str
    subject: str
    body: str


_SV_SIGNATURE = "Vänliga hälsningar\n{avsandare.namn}"
_EN_SIGNATURE = "Best regards,\n{avsandare.namn}"

DEFAULT_TEMPLATES: tuple[DefaultTemplate, ...] = (
    DefaultTemplate(
        "Uppföljning 1",
        1,
        "sv",
        "Följer upp mitt tidigare mejl",
        "Hej {kontakt.fornamn},\n\n"
        "Jag ville följa upp mitt mejl från {uppfoljning.senaste_utskick_datum}. "
        "Har du haft möjlighet att titta på det?\n\n" + _SV_SIGNATURE,
    ),
    DefaultTemplate(
        "Uppföljning 2",
        2,
        "sv",
        "Följer upp igen",
        "Hej {kontakt.fornamn},\n\n"
        "Jag hör av mig igen angående mitt mejl från {uppfoljning.senaste_utskick_datum}. "
        "Passar det med ett kort samtal någon av de närmaste dagarna?\n\n" + _SV_SIGNATURE,
    ),
    DefaultTemplate(
        "Sista uppföljning",
        3,
        "sv",
        "En sista uppföljning",
        "Hej {kontakt.fornamn},\n\n"
        "Jag har hört av mig några gånger och vill inte tjata, så det här blir mitt sista "
        "mejl i frågan. Hör gärna av dig om det blir aktuellt längre fram.\n\n" + _SV_SIGNATURE,
    ),
    DefaultTemplate(
        "Follow-up 1",
        1,
        "en",
        "Following up on my earlier email",
        "Hi {kontakt.fornamn},\n\n"
        "I wanted to follow up on my email from {uppfoljning.senaste_utskick_datum}. "
        "Have you had a chance to look at it?\n\n" + _EN_SIGNATURE,
    ),
    DefaultTemplate(
        "Follow-up 2",
        2,
        "en",
        "Following up again",
        "Hi {kontakt.fornamn},\n\n"
        "I am getting in touch again about my email from "
        "{uppfoljning.senaste_utskick_datum}. Would a short call in the next few days "
        "suit you?\n\n" + _EN_SIGNATURE,
    ),
    DefaultTemplate(
        "Final follow-up",
        3,
        "en",
        "One last follow-up",
        "Hi {kontakt.fornamn},\n\n"
        "I have been in touch a few times and do not want to be a bother, so this will be "
        "my last email on the subject. Feel free to get in touch if it becomes relevant "
        "later on.\n\n" + _EN_SIGNATURE,
    ),
)
LAST_DEFAULT_ATTEMPT = max(t.attempt_number for t in DEFAULT_TEMPLATES)


def template_language(preferred: str | None, org_default: str | None) -> list[str]:
    """The languages to try, in order: the contact's, then the organization's."""
    found: list[str] = []
    for language in (preferred, org_default, DEFAULT_LANGUAGE):
        if language in LANGUAGES and language not in found:
            found.append(language)
    return found


async def pick_follow_up_template(
    conn: Connection,
    org_id: UUID,
    attempt: int | None,
    language: str | None,
    *,
    org_default_language: str | None = None,
) -> dict[str, Any] | None:
    """The live default follow-up template for `attempt` (None: a manual reminder, treated
    as the first attempt) in `language`, falling back as the module describes. Runs in the
    caller's transaction for `org_id`; another organization's templates are never seen."""
    if org_default_language is None:
        cur = await conn.execute(
            "select default_locale from organizations where id = %s", (org_id,)
        )
        row = await cur.fetchone()
        org_default_language = row["default_locale"] if row else DEFAULT_LANGUAGE
    wanted = attempt if attempt and attempt > 0 else 1
    cur = await conn.execute(
        "select * from email_templates where organization_id = %s and purpose = %s"
        " and is_default and deleted_at is null and language = any(%s)"
        " and (attempt_number is null or attempt_number <= %s)",
        (org_id, PURPOSE, template_language(language, org_default_language), wanted),
    )
    candidates = [dict(r) for r in await cur.fetchall()]
    for lang in template_language(language, org_default_language):
        mine = [t for t in candidates if t["language"] == lang]
        exact = [t for t in mine if t["attempt_number"] == wanted]
        generic = [t for t in mine if t["attempt_number"] is None]
        earlier = sorted(
            (t for t in mine if t["attempt_number"] is not None),
            key=lambda t: t["attempt_number"],
            reverse=True,
        )
        for choice in (exact, generic, earlier):
            if choice:
                return choice[0]
    return None


def builtin_template(attempt: int | None, max_attempts: int, language: str) -> DefaultTemplate:
    """The seeded text, for an organization without any follow-up default: the first
    attempt's, the last attempt's ("Sista uppföljning") from the organization's maximum
    on, otherwise the second's."""
    wanted = attempt if attempt and attempt > 0 else 1
    if wanted == 1:
        number = 1
    elif wanted >= max_attempts:
        number = LAST_DEFAULT_ATTEMPT
    else:
        number = 2
    lang = language if language in LANGUAGES else DEFAULT_LANGUAGE
    return next(t for t in DEFAULT_TEMPLATES if t.attempt_number == number and t.language == lang)


async def seed_default_templates(conn: Connection, org_id: UUID) -> int:
    """The six defaults for a new organization, in the caller's transaction (whose
    `app.org_id` is `org_id`). Idempotent: a template whose attempt and language already
    have a live default is left out. Returns how many were inserted."""
    inserted = 0
    for template in DEFAULT_TEMPLATES:
        cur = await conn.execute(
            "insert into email_templates (organization_id, name, purpose, attempt_number,"
            " language, subject, body, is_default)"
            " select %(org)s, %(name)s, %(purpose)s, %(attempt)s, %(language)s, %(subject)s,"
            " %(body)s, true"
            " where not exists (select 1 from email_templates t"
            "   where t.organization_id = %(org)s and t.purpose = %(purpose)s"
            "   and coalesce(t.attempt_number, 0) = %(attempt)s and t.language = %(language)s"
            "   and t.is_default and t.deleted_at is null)",
            {
                "org": org_id,
                "name": template.name,
                "purpose": PURPOSE,
                "attempt": template.attempt_number,
                "language": template.language,
                "subject": template.subject,
                "body": template.body,
            },
        )
        inserted += cur.rowcount
    return inserted
