# Newsletter sync to the ESP

How the CRM keeps an organization's newsletter lists in its own email-marketing service (ESP, Brevo per [ADR 0003](../adr/0003-newsletter-esp.md)) in line with who may receive the newsletter (#141). People write and send the newsletter in the ESP. The CRM never sends ([R1](../hard-rules.md#r1-never-send-email)) and can reach only the endpoints in `crm.esp.allowlist` ([never-send.md](../email/never-send.md#newsletter-brevo)).

## Connecting (admin)

Inställningar → Nyhetsbrev → E-posttjänst (the tab is #146; the API is below). Each organization connects its **own** ESP account: Brevo is the organization's processor, not Älgamo's sub-processor ([underbitraden.md](../legal/underbitraden.md)).

1. In Brevo, create an API key. Brevo has no per-endpoint scopes; the allowlist in the CRM is what keeps the key away from campaigns and transactional mail.
2. In Brevo → Contacts → Settings → Contact attributes, create the text attributes `COMPANY`, `CRM_BASIS` and `CRM_ID`. `FIRSTNAME` and `LASTNAME` exist already. Brevo ignores attributes it does not know, so without these three a contact arrives with its name only.
3. In the CRM, paste the key and either the id of an existing list or a name for a new one ("Nyhetsbrev"). The CRM checks the key against Brevo before it stores it, and creates the list (in the folder "Älgamo CRM") if needed.

The key is stored only as Fernet ciphertext (`esp_connections.api_key_enc`, rotated by `crm secrets-reencrypt`). No answer, log line, history entry or audit entry contains it: the page and the history show `…` plus its last four characters.

## What reaches the ESP

**The audience** is `newsletter_audience_sql` from #138: a confirmed double opt-in or a documented existing-customer basis, not suppressed, not do-not-contact, not deleted. A cold prospect (only `legitimate_interest`) is never in it.

**A segment** names a shared people view (Sparade vyer, #43). Its list holds the view's matches **intersected with the audience**, so a segment can never add anyone. The view is evaluated as the segment's creator with read access, and must stay shared (`organization`). A view that was deleted or made private stops the segment's additions (the sync result says `view_unavailable`). Members already on the list stay there until they leave the audience. At most 50,000 matches per segment.

**Per contact**, only: the address, `FIRSTNAME`, `LASTNAME`, `COMPANY`, `CRM_BASIS` (`subscriber` or `customer`) and `CRM_ID` (the person's id). No phone numbers, notes, deals, custom fields or tags. Empty values are left out.

## One sync

`crm.newsletter.esp_sync.sync_org`, under a per-organization advisory lock (a second sync at the same time returns `{"skipped": "running"}`). Every step commits on its own, so a failure halfway keeps what was done:

1. **Erased contacts:** a link whose person was deleted (`person_id` null) has its ESP contact deleted by address, and then the link row is deleted.
2. **Compute** the audience and each active segment's members, and make sure each segment has its ESP list.
3. **Remove** every linked address from each list it should no longer be on (opted out, suppressed, do-not-contact, left a segment, segment deleted). A link left on no list is deleted.
4. **Upsert** new and changed contacts in batches of 500. The diff uses a hash of the payload above. Right before each batch, every address is checked again against the suppression list: an address suppressed during the run is not sent.
5. Record `last_sync_result` (counts only) and `esp.sync_completed` (when something changed). On error: `status = 'error'`, `last_error` with a short code, `esp.sync_failed`, and the next try after 2, 4, 8 … 60 minutes.

**When it runs:** cron `esp_sync` every minute picks the organizations from `crm_esp_sync_due_orgs()` (ids only). An organization is due every 15 minutes, or at once when `sync_requested_at` is set. That flag is set by a withdrawal or suppression (#138, including those from the ESP's webhooks: [esp-webhooks.md](esp-webhooks.md)), a GDPR erasure, a segment change, a new connection and "Synka nu". So an opt-out leaves every ESP list within about a minute.

**Disconnecting** ("Koppla från") stops the sync, wipes the key and deletes the links. The lists stay in the ESP. If erased contacts were still waiting for their ESP deletion, the answer says how many (`pending_erasures`), and an admin deletes them in Brevo.

## API (admin only: `org.settings.update`)

| Method and path under `/api/o/{org_slug}` | What |
|:--|:--|
| `GET /settings/newsletter/esp` | connection (provider, key hint, list, status, last error, `last_sync_result`) and segments |
| `PUT /settings/newsletter/esp` | `{provider, api_key?, audience_list_id? \| audience_list_name?}`: connect or change; without `api_key` the stored key is kept; a rejected key is a 422 and is not stored |
| `DELETE /settings/newsletter/esp` | disconnect; `{pending_erasures}` |
| `POST /settings/newsletter/esp/test` | `{ok, code}` (`esp.tested`) |
| `POST /settings/newsletter/esp/sync` | "Synka nu": 202, the job `esp_sync_org` with one job id per organization and minute |
| `GET/POST /settings/newsletter/segments`, `PATCH/DELETE /settings/newsletter/segments/{id}` | segments; a delete is soft and leaves the ESP list in place |

Connection and segment changes are in the field history (`esp_connection`, `newsletter_segment`) and audited (`esp.*`, ids, field names, counts and codes only).

## Data

`esp_connections`, `newsletter_segments` and `esp_contact_links` (migration `0082_esp_sync.sql`), all with FORCE RLS. A link holds the address and its suppression hash, because the ESP knows a contact by address and the erasure needs it after the person is gone. It is not a record: it has no history and no soft delete. The GDPR registry lists it as `null_link`.
