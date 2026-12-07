# Graph change notifications

Microsoft Graph tells the CRM when a mailbox folder changed, so a reply or a sent outreach shows up within a minute or two instead of at the next poll (#84). Polling (#76) stays as the safety net: a mailbox whose inbox and sent items both have a healthy subscription is polled every 15 minutes instead of every 5, and at once when a notification (or "Synka nu") asked for a sync.

Nothing here sends email, and no new permission is requested: a subscription on a folder's messages needs the mail read permission the mailbox connection already has ([never-send.md](never-send.md)).

## How it works

1. **Subscribe.** For each synced folder (inbox, sent items and the extra folders of #83) `crm.mail.subscriptions.ensure_for_mailbox` calls `POST /subscriptions` with `changeType = created,updated`, the resource `me/mailFolders('<folder>')/messages`, the two webhook addresses below, a random 64-character `clientState` and an expiry 10,000 minutes ahead (Graph's maximum for messages is 10,080). No resource data is requested, so no encryption certificate is needed and a notification carries no message content.
2. **Notify.** Graph posts to `POST /api/webhooks/graph/mail`. The handler verifies each notification's `clientState` against the SHA-256 stored for that subscription (constant time), flags that folder's cursor (`sync_requested_at`, the same flag as "Synka nu") and enqueues `mail_sync_mailbox` with the job id `mail-sync:<mailbox>`, so arq never queues a mailbox twice. It answers `202` at once. It never calls Graph and never reads mail, and nothing else in the payload is used.
3. **Sync.** The ordinary sync job reads the mailbox with its delta link. A mailbox is only ever ingested into the organizations it is linked to, exactly as with polling.

A notification that does not verify (unknown subscription, wrong or missing `clientState`) is ignored and still answered `202`, so the endpoint tells a prober nothing.

## Lifecycle

`POST /api/webhooks/graph/lifecycle` receives Graph's lifecycle notifications, verified the same way:

| Event | What the CRM does |
|:--|:--|
| `missed` | asks for a sync (the delta link catches up) |
| `reauthorizationRequired` | asks for a sync and enqueues `mail_subscribe_mailbox`, which renews |
| `subscriptionRemoved` | marks the subscription removed, enqueues `mail_subscribe_mailbox` (a new subscription) and a sync |

The job `mail_subscriptions_tick` runs hourly ([background jobs](../background-jobs.md)): it finds mailboxes without a subscription for the inbox or sent items (a mailbox connected in the last hour), with one that expires within 48 hours, with a failed one, or with a synced folder that has none, and enqueues `mail_subscribe_mailbox` for each. Renewal is `PATCH /subscriptions/{id}`; a subscription that is gone at Microsoft is replaced.

When a member disconnects the mailbox, the subscriptions are deleted at Microsoft (`DELETE /subscriptions/{id}`) before the credentials are shredded. This is best effort: a subscription that could not be deleted expires by itself within a week, and its notifications find no active row.

## The webhook routes

- Public: Microsoft calls them without a session. They are on the CSRF exemption list and in `PUBLIC_ROUTES`, each with the reason.
- A `validationToken` query parameter (Graph's handshake when a subscription is created or renewed) is echoed back as `200 text/plain`.
- Bodies over 64 KB are refused (`413`); at most 100 notifications per delivery are looked at. nginx limits the location to 1 MB and a 5 s read timeout.
- Rate limited per IP prefix: `graph_webhook`, 1,200 per minute in the app ([rate limits](../security/rate-limits.md)), plus the nginx zone `crm_graph`.
- The audit log records each delivery as an `http.request` row with actor type `system` and `actor: system:graph-webhook`. Nothing from the payload is stored or logged; the application log has counts only.

Graph marks an endpoint slow when more than 10 % of deliveries take over 10 seconds and drops notifications above 15 %, so the handlers do database lookups and one enqueue only.

## Data

`mail_subscriptions` (migration 0049) is per user, like `mail_accounts`: row-level security on the owner, no organization. It holds the folder, Microsoft's subscription id, the SHA-256 of the client state (never the secret), the expiry, a status (`active`, `failed`, `removed`) and when the last notification came.

The webhook has no session, so it reaches these rows only through definer functions that return ids and the hash:

| Function | Returns |
|:--|:--|
| `crm_mail_subscription_lookup(id)` | `mail_account_id`, `client_state_hash` |
| `crm_mail_subscription_notified(id)` | flags the folder's cursor; `mail_account_id`, `user_id` for the sync job |
| `crm_mail_subscription_removed(id)` | marks it removed; the same ids |
| `crm_mail_subscription_work(before, limit)` | the hourly job's mailboxes |

## Local development and staging

Graph only delivers to a public `https` address. With `APP_BASE_URL` on `http://localhost` nothing is subscribed and polling does all the work. On staging and production the address is `APP_BASE_URL` + `/api/webhooks/graph/mail`.

Not measured here: the acceptance criterion "p95 handler time under 500 ms behind nginx" needs a load test on the server.
