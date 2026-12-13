"""Utskick (#144): personal Outlook drafts for many contacts at once, one per contact, in
the member's own mailbox (folder "CRM-utskick"). The member opens and sends each draft
(R1): nothing here sends, and the drafts are ordinary `email_drafts` rows, so send
detection (#81), reply detection (#82) and follow-ups treat them like a single draft.

- `crm.outreach.batch`: the preview (recipients, skip rules, rendered emails), edits,
  start, cancel and retry.
- `crm.outreach.runner`: the worker job's work, one draft at a time per mailbox.
"""
