"""GDPR provenance and objection (#111).

- `settings`: the organization's privacy settings (default legal basis, the balancing
  test "Intresseavvägning", the privacy notice link, "Gallra efter (månader)").
- `contacts`: a contact's legal basis, data source, "Informerad om behandlingen" and
  "Kontakta inte" (any member sets it; only an admin clears it, with a note).
- `provenance`: `set_provenance` for import and e-mail auto-creation, and
  `merge_privacy_fields` for duplicate merges.

Each organization is its own controller: nothing here crosses organizations, so an
objection in one organization never affects another. Enforcement (drafts, follow-ups,
imports) is #112.
"""

LEGAL_BASES = ("legitimate_interest", "contract", "consent", "legal_obligation", "other")
DATA_SOURCES = ("manual", "import", "email", "web_form", "referral", "event", "other")
