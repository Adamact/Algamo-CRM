# Utgående webhooks: signed record events to your own systems (#137)

When a company, contact, deal or quote changes, the CRM can post a signed event to a URL
that an organization admin chooses, such as an accounting system, a data warehouse or an
automation tool. This page is for whoever builds the receiving side. It also describes
what the CRM guarantees.

Webhooks carry record data only. They never carry email bodies, mailbox content, tokens or
secrets, and they never send email (R1).

## Setting up a webhook

An admin opens **Inställningar → Webhooks** and chooses **Ny webhook**:

| Field | Meaning |
| --- | --- |
| Namn | For the admin, e.g. "Ekonomisystemet". |
| Adress (https) | Where events are posted. It must use `https://` on port 443 and resolve only to public addresses (see [Address rules](#address-rules)). |
| Händelser | The event types to send (see [Events](#events)). |
| GDPR confirmation | The admin confirms that personal data in the events (contact names, email addresses, and so on) leaves the CRM, and that the organization is the controller answerable for the recipient. Who confirmed it, and when, is kept on the webhook and in its history. |

The page then shows the webhook's **secret** (`whsec_…`) with "Kopiera". The secret is
shown **only once**. The CRM keeps it encrypted, because it signs every delivery with it,
and never shows, logs or exports it again. Keep it in the receiver's server-side
configuration, never in source control (R2).

Each webhook has these buttons:

- **Skicka testhändelse** sends a `ping` event, even when the webhook is inactive.
- **Inaktivera / Aktivera** stops or resumes deliveries. Turning a webhook on again resets
  its failure count.
- **Leveranser** shows the last 50 deliveries with status, attempts and the start of the
  receiver's answer. **Försök igen** sends a failed or abandoned delivery again.
- **Ta bort** stops the webhook. Deliveries not yet sent are dropped.

Every change is in the webhook's history and in the audit log (`webhook.*`). The audit
records ids only, never the URL or the secret.

## Events

| Type | When |
| --- | --- |
| `company.created`, `company.updated`, `company.deleted`, `company.restored` | A company is created, edited, moved to Papperskorg or restored. |
| `person.*`, `deal.*`, `quote.*` | The same for contacts, deals and quotes. |
| `deal.stage_changed` | A deal moves to another stage. It is sent **in addition to** `deal.updated`, so subscribe to the one you need. |
| `ping` | **Skicka testhändelse**. |

A GDPR erasure (#116) sends no event.

### Payload

```json
{
  "id": "evt_6f1c0b2e9a8d4c3b8e7f6a5b4c3d2e1f",
  "type": "deal.stage_changed",
  "occurred_at": "2026-12-12T09:15:02.481Z",
  "organization_id": "0b6f…",
  "actor": { "type": "user", "name": "Åsa Exempelsson" },
  "data": {
    "object": { "id": "…", "name": "Sponsring 2027", "stage": { "id": "…", "name": "Demo genomförd" }, "…": "…" },
    "changes": { "stage_id": { "before": "…", "after": "…" } }
  }
}
```

- `data.object` is the record as `GET /api/v1/<resource>/<id>` returns it (#135), at the
  moment the change was committed. For `*.deleted` it is the record in Papperskorg.
- `data.changes` holds the changed fields with their values before and after, exactly as
  `GET /api/v1/<resource>/<id>/history` shows them. It is empty for `created`, `deleted`
  and `restored`.
- `actor.type` is `user`, `api` (a public API key: `name` is "API: <key name>"), `system`
  or `import`.

### Delivery guarantees

- **Transactional.** An event is written in the same database transaction as the change.
  A change that is rolled back sends nothing, and a committed change always has its event.
- **At least once.** A delivery can arrive more than once, for example when your answer
  is lost on the way back. **Deduplicate on `id`** (also sent as `X-Algamo-Event-Id`). It
  is the same on every retry, and it is shared by every webhook that receives the event.
- **Order is not guaranteed.** Use `occurred_at`, or fetch the record from `/api/v1` when
  order matters.
- **Answer quickly.** Reply with any `2xx` within 10 seconds, then do the work. The whole
  request, answer included, must finish within 15 seconds, or it counts as a failed
  attempt ("Timeout"). Only the first 500 characters of the answer are read and shown in
  the delivery log. Redirects are not followed, and the CRM uses no proxy.

### Retries and auto-disable

A delivery that gets anything other than `2xx`, or no answer, is tried again after 1 min,
5 min, 30 min, 2 h, 6 h, 12 h and 24 h. After the eighth attempt it is abandoned
("Gav upp"). It can still be sent with **Försök igen** while its payload is kept (30 days).

After **20 failed deliveries in a row** the CRM turns the webhook off. The organization's
owners and admins then get the in-app notice "Webhooken {namn} har inaktiverats efter
upprepade fel". The CRM never emails it. Fix the receiver, then choose **Aktivera**.

### Retention

A delivery's payload and the receiver's answer are kept for 30 days, then cleared by the
daily `webhook_purge` job (audited as `webhook.deliveries_purged`). The log row itself
(type, status, attempts) stays. A GDPR erasure of a contact clears, at once, the payloads
of every delivery about that contact or naming them.

## Verifying a delivery

```
POST <your URL>
Content-Type: application/json
User-Agent: Algamo-CRM-Webhooks/1
X-Algamo-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256(secret, "<t>." + raw body)>
X-Algamo-Event-Id: evt_…
X-Algamo-Event-Type: deal.stage_changed
```

This is the same scheme as the inbound forms (docs/integrations/inbound-forms.md), so one
verifier serves both directions. The receiver must:

1. compute the HMAC over the **raw body bytes**, before any JSON parsing;
2. compare in constant time against every `v1=` value in the header;
3. refuse a timestamp more than **5 minutes** from its own clock (replays);
4. deduplicate on the event id.

### Python

```python
import hashlib
import hmac
import time


def verify(header: str, body: bytes, secret: str, tolerance: int = 300) -> bool:
    pairs = [p.split("=", 1) for p in header.split(",") if "=" in p]
    signatures = [v for k, v in pairs if k == "v1"]
    try:
        timestamp = int(next(v for k, v in pairs if k == "t"))
    except (StopIteration, ValueError):
        return False
    if abs(time.time() - timestamp) > tolerance:
        return False
    expected = hmac.new(
        secret.encode(), str(timestamp).encode() + b"." + body, hashlib.sha256
    ).hexdigest()
    return any(hmac.compare_digest(expected, s) for s in signatures)
```

With Flask, pass `request.get_data()`. With FastAPI, pass `await request.body()`.

### Node.js

```js
const crypto = require("node:crypto");

function verify(header, rawBody, secret, toleranceSeconds = 300) {
  const parts = header.split(",").map((p) => p.split("="));
  const timestamp = Number(parts.find(([k]) => k === "t")?.[1]);
  const signatures = parts.filter(([k]) => k === "v1").map(([, v]) => v);
  if (!Number.isInteger(timestamp)) return false;
  if (Math.abs(Date.now() / 1000 - timestamp) > toleranceSeconds) return false;
  const expected = crypto
    .createHmac("sha256", secret)
    .update(`${timestamp}.`)
    .update(rawBody)
    .digest("hex");
  return signatures.some(
    (s) =>
      s.length === expected.length &&
      crypto.timingSafeEqual(Buffer.from(s), Buffer.from(expected)),
  );
}
```

With Express, read the raw body with `express.raw({ type: "application/json" })`, not
`express.json()`.

## Address rules

These rules protect the CRM's own network (SSRF). They are checked when the webhook is
saved, and again at **every** delivery, because DNS can change.

- Only `https://`, only port 443, and no user name or password in the URL.
- The host name must resolve, and **every** address it resolves to must be public.
  Private, loopback, link-local (including the cloud metadata address), carrier-grade NAT,
  multicast, reserved, NAT64/6to4 and IPv4-mapped forms of those are refused, as are
  `localhost`, `*.local` and `*.internal`.
- The request goes to the address that was checked, with the host name as the TLS name
  and `Host` header, so a DNS answer that changes between the check and the request
  cannot redirect it. Redirects are not followed.

A delivery refused by these rules is logged as `blocked: private_address` and retried
like any other failure.
