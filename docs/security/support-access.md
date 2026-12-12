# Support access (#33)

The platform admin runs the CRM but cannot see any organization's data (#17). When an
organization asks for help ("min import ser konstig ut"), one of its owners can grant the
platform admin **temporary, audited access** that ends by itself. There is no permanent
backdoor and no impersonation of a member.

## For an owner: Inställningar → Support

**Ge supportåtkomst** takes three choices:

- **Nivå:** *Endast läsa* or *Läsa och ändra*.
- **Varaktighet:** 1, 2 (default), 8 or 24 hours.
- **Anledning:** shown in the list. It is not written to the audit log, because it is free
  text.

If `PLATFORM_ADMIN_USER_IDS` lists several active accounts, the owner also picks **Till**.

The list shows every grant with its status (*Aktiv*, *Utgången*, *Återkallad*), who gave
it and when it was first used. **Återkalla** ends an active grant at once.

- **Owners** grant and revoke (`support.grant`).
- **Admins** see the list but cannot change it.
- **Other roles** do not see the section.

## For the platform admin

- **Finding the organization.** The organization switcher lists it under
  **Supportåtkomst** with the level.
- **Banner.** While working there, a red banner reads "Supportåtkomst – går ut {tid}
  ({nivå})".
- **Level.** *Endast läsa* works as the `read_only` role and *Läsa och ändra* as `member`
  (the #17 matrix). Settings, members, exports and GDPR erasure need admin rights, so they
  stay closed. List exports and imports, which members may run, are withheld from a
  support session at either level (`SUPPORT_WITHHELD`).
- **No mailboxes.** A support session never touches one. Every mail route answers 403
  `support_session_not_allowed`, so the platform admin's own mailbox cannot be linked into
  the organization and no draft is ever created in it (follow-up and quote drafts
  included). It cannot start "Hämta e-posthistorik", and an address it adds to a contact
  does not start one either: that search runs in every member's mailbox.
- **No ownership.** A support session never becomes an owner (Ansvarig) of a record, and
  it cannot save personal views. Records it creates have no owner, so a member can take
  them over.

## How it works

| Part | Where |
| --- | --- |
| Table `support_access_grants`: org-scoped, RLS, field history. Never deleted; a grant ends by revocation or expiry. | `migrations/0069_support_access_grants.sql` |
| Per-request check: no membership, user is in `PLATFORM_ADMIN_USER_IDS`, so ask `crm_support_access(user, slug, now)` (definer, returns one active grant or nothing). A membership always wins. Without a grant the answer is the same 404 as for any stranger. | `crm.tenant.context`, `crm.tenant.support_access` |
| `app.actor_type = 'support'` on every transaction: history shows "{namn} (support)" and the audit log has the support actor, including the `http.request` rows. | `crm.tenant.tx.org_tx`, `crm.audit.service` |
| Revocation and expiry apply to the next request, because the grant is re-checked every time. So does the granting owner losing owner rights: demoted, deactivated or removed, the grant stops working (an organization's offboarding, which ends every membership, does not end it). The definer functions answer only for the caller's own `app.user_id`. | `crm_support_access`, `migrations/0073_support_grants_follow_the_granting_owner.sql` |
| Every request of a support session is audited, reads included: an `http.request` row with the route template, the record ids in the path and the status, never content, so the owner sees what was looked at. Members' reads are not audited. | `crm.audit.middleware` |
| `support_access_expiry` runs every 5 minutes and writes `support.expired` once per grant that ran out (`expired_logged_at`). | `crm.worker.jobs.support_access_expiry` |

**Audit actions:**

- `support.granted`: level, hours, end time, grantee.
- `support.revoked`.
- `support.session_started`: the first request made with the grant.
- `support.expired`: written by the job.

All four appear in Granskningslogg with Swedish labels.

## GDPR

The platform admin processes the organization's data **on behalf of the controller** (the
organization) and only on its instruction, which is the grant. The DPA and the processing
record (#113) should describe support access as processing on the controller's behalf:
limited in time, chosen by the controller and logged in the controller's own audit log.
