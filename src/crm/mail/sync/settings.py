"""The organization's mail settings section (#76, stored with the org settings of #23):
how much history a newly connected mailbox brings in. The admin sees it as **Hämta
historik för de senaste {n} dagarna**; a mailbox linked to several organizations uses the
largest value on its first sync, and each newly linked organization its own on the
backfill."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from crm.tenant.settings import register_settings_section

DEFAULT_BACKFILL_DAYS = 90
MAX_BACKFILL_DAYS = 365


class MailSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    backfill_days: int = Field(default=DEFAULT_BACKFILL_DAYS, ge=1, le=MAX_BACKFILL_DAYS)
    # "Matcha e-post på företagets domän" (#77): an address at a Företag's domain links
    # the email to that company when no contact matches.
    match_company_domain: bool = True
    # "Räkna även e-post som skickats direkt från Outlook (utan CRM-utkast)" (#81): an
    # outbound message to a contact counts as outreach even without a CRM draft.
    count_direct_outlook_sends: bool = True
    # "Räkna alla senare mejl från kontakten som svar" (#82, #126): any message from a
    # contact after an outreach to them is a reply. Off: only an answer in the outreach's
    # own conversation (In-Reply-To/References, the same thread) counts.
    count_any_message_as_reply: bool = True
    # "Standard för nya anslutningar" (#80): how much of a newly linked mailbox the other
    # members see; each member changes their own link afterwards.
    default_email_share_level: Literal["metadata", "subject", "full"] = "subject"


MAIL_SETTINGS = register_settings_section("mail", MailSettings)
