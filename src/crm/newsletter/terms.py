"""The vocabulary of newsletter consent (#138): the values the migration's check
constraints allow, and how a withdrawal maps to a suppression reason."""

from typing import Final

CHANNEL: Final = "newsletter"

BASES: Final = ("double_opt_in", "existing_customer")
STATUSES: Final = ("pending", "confirmed", "withdrawn", "expired")
# A consent that still counts: at most one per address and channel (partial unique index).
ACTIVE: Final = ("pending", "confirmed")
SOURCES: Final = ("website_form", "crm_manual", "esp_import")
WITHDRAWAL_SOURCES: Final = (
    "esp_unsubscribe",
    "esp_bounce",
    "esp_complaint",
    "crm_manual",
    "erasure",
)
REASONS: Final = (
    "unsubscribed",
    "hard_bounce",
    "complaint",
    "manual_opt_out",
    "erased",
    "admin_block",
)

# A withdrawal always leaves a suppression with the matching reason ...
REASON_FOR_WITHDRAWAL: Final[dict[str, str]] = {
    "esp_unsubscribe": "unsubscribed",
    "esp_bounce": "hard_bounce",
    "esp_complaint": "complaint",
    "crm_manual": "manual_opt_out",
    "erasure": "erased",
}
# ... and a suppression ends the address's live consent with the matching source.
WITHDRAWAL_FOR_REASON: Final[dict[str, str]] = {
    "unsubscribed": "esp_unsubscribe",
    "hard_bounce": "esp_bounce",
    "complaint": "esp_complaint",
    "manual_opt_out": "crm_manual",
    "admin_block": "crm_manual",
    "erased": "erasure",
}

# A company is a customer when it has a won deal, or a status with one of these option
# values. The seeded "Kund" option is `customer` in every template that has customers
# (crm.kunder.company_entity); the value is stable when an organization renames the label.
CUSTOMER_STATUSES: Final = ("customer",)
# The outreach status "Ej intresserad" (crm.kunder.person_entity).
NOT_INTERESTED: Final = "not_interested"

# Why a batch draft (#144) skips a contact, in the order they are checked.
SKIP_REASONS: Final = ("deleted", "do_not_contact", "not_interested", "no_email", "suppressed")

# The IP address and user agent are kept this long after a consent ended.
IP_RETENTION_MONTHS: Final = 24
