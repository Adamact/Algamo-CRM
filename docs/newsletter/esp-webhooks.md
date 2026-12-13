# ESP webhooks and the nightly reconciliation

How the CRM learns about unsubscribes, hard bounces, spam complaints and confirmed signups from the organization's ESP (#142), so that nobody who said no gets the next batch draft or is put back on a list by the sync ([esp-sync.md](esp-sync.md)). The CRM never sends ([R1](../hard-rules.md#r1-never-send-email)).

## Setting it up (admin)

On Inställningar → Nyhetsbrev → E-posttjänst (the tab is #146), after connecting:

1. **Registrera webhook** (`POST /settings/newsletter/esp/webhook`). The CRM creates a random token (32 bytes) and registers `https://<crm>/api/webhooks/esp/<connection id>` in Brevo as a marketing webhook for unsubscribes, hard bounces, spam complaints and list additions, with the token as bearer authentication. Only the token's SHA-256 is stored; the token is in no answer, log or history.
2. **Skapa ny webhook-nyckel** (`POST /settings/newsletter/esp/webhook/rotate`) does the same with a new token. The old one stops working at once.
3. Optionally, the operator sets `ESP_WEBHOOK_ALLOWED_NETWORKS` to Brevo's published sending ranges ([Brevo IP ranges](https://help.brevo.com/hc/en-us/articles/15127404548498-Brevo-IP-ranges-List-of-publicly-exposed-services)). Copy them from that page when setting it; they are not in the repo because they change.

"Koppla från" wipes the token: the webhook is answered 404 from then on.

The page shows when the last webhook arrived and the last reconciliation's counts. It warns "Webhooks verkar inte komma fram – kontrollera inställningarna i e-posttjänsten." when a reconciliation in the last 30 days found an opt-out no webhook had delivered and no webhook arrived in those 30 days.

## The endpoint

`POST /api/webhooks/esp/{connection_id}`, no session. In order: the sender's network (when configured), a per-IP limit, a body of at most 64 KB, the connection (404 for an unknown, disconnected or deleted one), the bearer token in constant time (401 with no detail), 600 requests a minute per connection, then the JSON (one event or a list of at most 100). Each event is stored once in `esp_webhook_events` (unique per connection and event key: Brevo's events carry no id, so the key is the SHA-256 of the event's canonical JSON) and the answer is 200 at once. Nothing is stored before the token matched, and nothing from the body is logged.

The row holds the event type, the address's suppression hash, when it happened and, after processing, the result. Until it is processed it also holds the address, Fernet-encrypted and bound to the row (job arguments are ids only, so Redis never sees it). Processing wipes it. The `esp_webhook_process` job gets the event's id.

## What each event does

Applied by `esp_webhook_process` as the system ("Nyhetsbrevssynk"): the consent's history and the timeline show it with that actor, and each applied event writes `esp.event_applied`.

| Event | Effect |
|:--|:--|
| Unsubscribe | The live consent is withdrawn (`esp_unsubscribe`) and an `unsubscribed` suppression is added. For an address the CRM does not know, the suppression is added all the same (hash only), so a later import or signup is blocked. |
| Hard bounce | Withdrawn (`esp_bounce`), suppression `hard_bounce`: the contact shows "Spärrad – studsade". |
| Spam complaint | Withdrawn (`esp_complaint`), suppression `complaint`, and an in-app notice to the contact's owner (the admins when it has none): "{namn} markerade nyhetsbrevet som skräppost och har spärrats för utskick". "Kontakta inte" is **not** set; the owner decides. |
| List addition | Brevo's sign of a confirmed double opt-in (it has no DOI event). The CRM confirms the address's pending double opt-in only when Brevo, **read again**, has the contact on the audience list and not blocklisted. A confirmation is the one event that lets mail go out, so a webhook alone is not enough for it. |
| Soft bounce, anything else | Stored as `ignored`; Brevo retries soft bounces itself. |

Every opt-out also requests a sync, so the address leaves the ESP's other lists within a minute.

**Out of order:** a confirmation older than the address's latest withdrawal or suppression never re-activates the consent, and an unsubscribe older than a later confirmation never ends it (both `ignored`). An opt-out already in effect is a `duplicate`, and so is the same webhook delivered twice.

## The nightly reconciliation

`esp_reconcile`, daily at 03:30. For every organization with a connection, it asks Brevo for the contacts that are blocklisted or unsubscribed from a list since the last successful run minus a day, and suppresses each address the CRM has not suppressed yet (as an unsubscribe). It is idempotent: a second run the same day applies nothing. It records `last_reconciled_at`, the counts (`esp.reconcile_completed`) or the error (`esp.reconcile_failed`). Before that it applies any event whose job never ran (still unprocessed after 10 minutes, e.g. the queue was down), and afterwards it deletes webhook events 180 days after they were processed (`esp.webhook_events_purged`).

## Data

`esp_webhook_events` (migration `0083_esp_webhook_events.sql`), FORCE RLS. No payload ever, and no address once processed (`email_enc` is in `crm secrets-reencrypt`). It is a log, not a record, so it has no history and no soft delete. The public endpoint finds the organization through `crm_esp_webhook_connection(id)` (definer: the organization and token hash of a connected connection, nothing else). The work goes on in that organization's transaction under row-level security; the app role has no BYPASSRLS.
