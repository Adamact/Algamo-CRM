# Email re-matching and history backfill

Only mail that involves a known contact or company is stored (#77). When contacts change,
#79 keeps stored mail linked correctly and brings in older mail for new addresses.

## Events

The Kunder services emit domain events (`crm.kunder.events`) inside their transaction:

- **`ContactEmailsChanged`:** a contact was created or restored, or an address was added,
  changed or removed. Imports (#60) and merges (#62) emit the same event.
- **`CompanyDomainChanged`:** a company's domain was set, changed or cleared, or the
  company was restored.

The mail epic's handlers (`crm.mail.events`) only enqueue worker jobs:

- jobs are deferred a few seconds, so they run after the commit;
- they are deduplicated per record in 10-second buckets;
- they never call Graph or re-match inline.

A queue that is down never fails the user's change.

## Re-matching (`crm.mail.rematch`)

`mail_rematch_contact` and `mail_rematch_company` run in one organization as the system
actor ("E-postsynk"), so every link change shows in history as the mail sync.

- **Contacts:**
  - The contact's addresses link participants with those addresses.
  - An address that was removed unlinks its participants, which may then match a company
    by domain.
  - A soft-deleted contact keeps its links, so a restore brings the timeline back.
- **Companies:**
  - The domain links unmatched participants at that domain and its subdomains.
  - Participants matched by a domain the company no longer has are unlinked.
  - Free-mail domains and the organization's `match_company_domain` setting are respected.

## History backfill for an address (`crm.mail.address_backfill`)

Triggered when a contact is created or gets a new address, and by **Hämta
e-posthistorik** on the Kontaktperson page (`POST /api/o/{slug}/people/{id}/email-backfill`).

- **Fan-out:** `mail_backfill_contact` plans one `mail_backfill_mailbox` job per member
  mailbox with an active, syncing link.
- **Search:** each mailbox job runs with that member's own token. It calls
  `GET /me/messages?$search="participants:<address>"&$top=50` (newest first, paged) and
  drops anything outside the organization's backfill window in code, because `$search`
  cannot be combined with `$filter` or `$orderby`.
- **Storage:** results go through the normal ingestor (#77, including exclusions #78) for
  that organization only.
- **Limits** (Redis):
  - one backfill per address per hour;
  - at most 200 contacts per mailbox per day;
  - bulk imports queue backfills like everything else.
- **Progress:** `GET …/email-backfill` returns `{status: idle|running|done, found}`. The
  page shows "Hämtar e-posthistorik…" and then "{n} meddelanden hittades".

## Spike: KQL `participants:` through Graph `$search`

**Not yet verified against live tenants.** This environment has no real work or personal
mailbox, so tonight's tests ran the search against recorded-style mocks and the fake
provider only.

Before relying on it in production, run a search for a known correspondent:

1. against one work or school account and one personal account;
2. compare the result with Outlook's own search.

If `participants:` is unreliable:

- switch `GraphMailProvider.search_messages` to two searches, `from:<address>` and
  `to:<address>`, merging the results;
- if those also fail, record it here and rely on the per-organization backfill (#76).
