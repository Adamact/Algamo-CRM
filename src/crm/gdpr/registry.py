"""The personal-data registry (#115): every table that holds data about a person, how its
rows link to a data subject, where the register extract puts them and how erasure (#116)
and offboarding (#118) treat them. The single input for all three.

tests/integration/test_gdpr.py fails when a table has a column that links to a person
(`contact_id`, `*_contact_id`, `person_id`, `email`, `email_address`,
`address_normalized`, `handle`, `user_id`, or any foreign key to `people`) and is neither
registered here nor listed in `NO_PERSONAL_DATA` with a reason. Later epics register
their tables in this file.
"""

from dataclasses import dataclass
from typing import Literal

Subject = Literal["contact", "user", "email"]
Erase = Literal["delete", "null_link", "redact", "delete_if_orphan", "keep"]


@dataclass(frozen=True)
class PersonalTable:
    table: str
    subject: Subject
    # How a row links to the subject (column or short SQL description).
    link: str
    # The export file, or None when it is never exported (secrets, tokens).
    export: str | None
    erase: Erase
    note: str = ""


REGISTRY: tuple[PersonalTable, ...] = (
    # --- contacts ----------------------------------------------------------------------
    PersonalTable("people", "contact", "id", "kontakt.json", "delete"),
    PersonalTable("person_emails", "contact", "person_id", "kontakt.json", "delete"),
    PersonalTable("person_tags", "contact", "person_id", "relationer.json", "delete"),
    PersonalTable("person_name_keys", "contact", "person_id", None, "delete",
                  "the normalized name for duplicate search (#63); the trigger removes it "
                  "with the person"),
    PersonalTable("note_links", "contact", "person_id", "relationer.json", "delete_if_orphan",
                  "the note itself is erased when it links to nobody else"),
    PersonalTable("task_links", "contact", "person_id", "relationer.json", "delete_if_orphan",
                  "the task itself is erased when it links to nobody else"),
    PersonalTable("deals", "contact", "primary_contact_id", "relationer.json", "null_link"),
    PersonalTable("esp_contact_links", "contact", "person_id", None, "null_link",
                  "what the newsletter sync put in the organization's ESP (#141): the delete "
                  "of the contact nulls person_id, and the next sync deletes the ESP contact "
                  "by address and then the row"),
    PersonalTable("api_idempotency_keys", "contact", "record ids in response_body", None,
                  "delete", "public API responses kept 24 hours for Idempotency-Key replays "
                  "(#136); a stored response that shows an erased record is deleted"),
    PersonalTable("quotes", "contact", "contact_person_id", "relationer.json", "null_link",
                  "the quote stays with its deal and company, without the contact person"),
    PersonalTable("attachments", "contact", "target_id (a quote with the contact as "
                  "contact_person_id)", "relationer.json", "delete",
                  "the PDFs of the contact's quotes (#122): the extract lists each version "
                  "by file name under its quote; the files are erased with the contact"),
    PersonalTable("email_participants", "contact", "contact_id or address", "epost.json",
                  "delete", "also matched by address for unlinked participants"),
    PersonalTable("email_messages", "contact", "via email_participants", "epost.json",
                  "delete", "the whole message, with its participants and sources"),
    PersonalTable("email_drafts", "contact", "contact_id or address", "utkast.json",
                  "delete", "prepared emails; also matched by address for a Cc"),
    PersonalTable("calendar_event_participants", "contact", "person_id or email",
                  "moten.json", "delete", "a contact's part in a synced meeting (#127)"),
    PersonalTable("calendar_events", "contact", "via calendar_event_participants",
                  "moten.json", "delete",
                  "meetings with no other external participant are deleted with the contact"),
    PersonalTable("outreach_batch_items", "contact", "person_id", "utskick.json", "delete",
                  "the contact's email in an utskick (#144), with what the member changed"),
    PersonalTable("follow_ups", "contact", "contact_id", "uppfoljning.json", "delete",
                  "what fell due for the contact and how it ended"),
    PersonalTable("outreach_events", "contact", "contact_id", "uppfoljning.json", "delete",
                  "when the contact was reached out to or answered; no message text"),
    PersonalTable("import_rows", "contact", "result_record_id or match_record_id", None,
                  "redact", "staged import values; cleared by erase_import_data_for_record"),
    PersonalTable("inbound_submissions", "contact", "created_person_id or payload email",
                  None, "redact", "website form submissions (#123): the payload is cleared by "
                  "erase_inbound_data_for_person and after 90 days; what it said is in the "
                  "contact, the note and the follow-up, which the extract holds"),
    PersonalTable("newsletter_signups", "contact", "person_id or email_hash", None,
                  "redact", "website newsletter signups (#143): the address is encrypted on "
                  "the row only until the signup is processed; erase_signup_data clears the "
                  "contact, the hash and any payload; the consent, which the extract holds, "
                  "is the record of the signup"),
    PersonalTable("webhook_deliveries", "contact", "entity_id or the payload's ids", None,
                  "redact", "outgoing webhook events (#137): the payload is cleared by "
                  "erase_webhook_data_for_person and after 30 days; the record itself is in "
                  "the extract"),
    PersonalTable("record_events", "contact", "entity_id (person and its children)",
                  "historik.json", "redact", "field history; values redacted, not deleted"),
    PersonalTable("merge_operations", "contact", "survivor_id or merged_id (person merges)",
                  None, "redact", "undo snapshots of merged contacts; cleared by "
                  "scrub_merge_snapshots_for_record (crm.merge.service); undo is then refused"),
    PersonalTable("gdpr_erasure_log", "contact", "subject_contact_id", None, "keep",
                  "the record that an erasure happened: an id and keyed hashes, no name"),
    PersonalTable("gdpr_suppressions", "email", "email_hash (keyed, per organization)", None,
                  "keep", "keeps an erased person from coming back; never a plain address"),
    PersonalTable("marketing_consents", "contact", "person_id or email_hash", "nyhetsbrev.json",
                  "delete", "newsletter consents with their proof (#138); also matched by "
                  "address for a signup that was never linked to the contact"),
    PersonalTable("marketing_suppressions", "email", "email_hash (keyed, per organization)",
                  "nyhetsbrev.json", "keep", "who said no to bulk mail (#138); survives an "
                  "erasure, which adds an 'erased' row; never a plain address"),
    # --- members (users) ---------------------------------------------------------------
    PersonalTable("users", "user", "id", "profil.json", "keep",
                  "a user is global; the organization removes the membership, not the user"),
    PersonalTable("memberships", "user", "user_id", "medlemskap.json", "keep"),
    PersonalTable("audit_log", "user", "actor_user_id", "granskningslogg.json", "keep",
                  "append-only; exported as action and time only"),
    PersonalTable("invitations", "email", "email", "medlemskap.json", "delete"),
    PersonalTable("favorites", "user", "user_id", None, "delete"),
    PersonalTable("email_exclusions", "user", "user_id", None, "delete"),
    PersonalTable("mail_accounts", "user", "user_id", "postlada.json", "keep",
                  "the user's own connection; metadata only"),
    PersonalTable("mail_account_org_links", "user", "user_id", "postlada.json", "delete"),
    PersonalTable("membership_mail_preferences", "user", "user_id", None, "delete",
                  "how the member opens drafts in this organization: a setting"),
    PersonalTable("notification_preferences", "user", "user_id", None, "delete",
                  "which in-app notification types the member wants here (#96): settings"),
    PersonalTable("notifications", "user", "recipient_user_id", None, "delete",
                  "the member's in-app notifications (#96): types, counts and record ids; "
                  "names are read when shown, so a contact's erasure leaves no name here"),
    PersonalTable("mail_tenant_consents", "user", "requested_by_user_id", None, "keep",
                  "which member asked IT for admin consent: an id, a tenant and a status"),
    PersonalTable("email_message_sources", "user", "user_id", None, "delete"),
    PersonalTable("mail_sync_cursors", "user", "user_id", None, "delete"),
    PersonalTable("imap_sync_states", "user", "user_id", None, "delete",
                  "where the IMAP poll of the member's mailbox stands (#126): UIDs and times"),
    PersonalTable("gmail_sync_states", "user", "user_id", None, "delete",
                  "where the Gmail sync of the member's mailbox stands (#125): a history id"),
    PersonalTable("mcp_grants", "user", "user_id", None, "delete",
                  "the member's Claude connections (#391): a client name, scopes and times;"
                  " their codes and tokens (hashes) go with them"),
    PersonalTable("calendar_sync_states", "user", "user_id", None, "delete",
                  "calendar delta links and sync status of the member's mailbox (#127)"),
    PersonalTable("mail_subscriptions", "user", "user_id", None, "delete",
                  "Graph notification subscriptions of the member's mailbox: ids and a hash"),
    PersonalTable("mail_account_credentials", "user", "user_id", None, "delete",
                  "encrypted tokens: never exported"),
    PersonalTable("user_identities", "user", "user_id", None, "keep",
                  "sign-in identities: never exported"),
    PersonalTable("user_sessions", "user", "user_id", None, "keep",
                  "session hashes: never exported"),
    PersonalTable("password_reset_tokens", "user", "user_id", None, "delete",
                  "token hashes: never exported"),
    PersonalTable("user_notice_dismissals", "user", "user_id", None, "keep",
                  "which platform notices the user dismissed (#114): a key and a time, "
                  "no organization's data"),
)  # fmt: skip

# Tables with a matching column name that hold no data about a data subject.
NO_PERSONAL_DATA: dict[str, str] = {}


def registered(table: str) -> bool:
    return table in NO_PERSONAL_DATA or any(t.table == table for t in REGISTRY)
