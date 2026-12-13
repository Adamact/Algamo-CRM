# Newsletter signups from the website (#143)

People subscribe to the newsletter with a form on the organization's website. The
website's **server** posts each signup to the CRM, which is the system of record for
consent (#138). The CRM then:

1. stores a `pending` consent with its proof: the exact checkbox text and its version, the
   time, the source, and the IP address and user agent if the organization keeps them
   (Inställningar → Nyhetsbrev, "Spara IP-adress");
2. asks the organization's ESP (Brevo, #140) to send its **double-opt-in confirmation
   email**. The ESP sends it, not the CRM (R1);
3. confirms the consent when the ESP reports the confirmation through its webhook (#142).

Only then is the person in the newsletter audience (#141). This page is for whoever
builds the website side. Building the form on algamo.se is a separate task outside this
repository.

## The form

- **An unticked checkbox** with the endpoint's consent text, word for word, and a link to
  the privacy notice. Consent must be freely given, specific, informed and unambiguous
  (GDPR art. 4.11 and 7): never tick it in advance and never hide it in other terms.
- Send the version of the text the checkbox showed (`consent_text_version`). When an admin
  changes the text, the version goes up by one. The previous version keeps working, so the
  website can switch without losing signups; any older version is refused.
- A hidden **honeypot** field that people leave empty. Send its value as `honeypot`.
- After the post, show "Tack! Kolla din inkorg och bekräfta din anmälan." whatever the
  answer was. The ESP's confirmation link leads to the endpoint's redirect URL.

**In Brevo**, create the confirmation as a *double opt-in (DOI) template* (Campaigns →
Templates, with the `{{ doubleoptin }}` link), in Swedish, and give its id to the endpoint.
The connection (#141) and its webhook (#142) must be set up first: without the webhook no
signup is ever confirmed.

The confirmation email is part of obtaining consent and contains no marketing. Whoever
writes the ESP template should keep it that way.

## Setting up an endpoint

An admin creates the endpoint under **Inställningar → Nyhetsbrev → Anmälningsformulär**
(the settings tab is #147; until then, the API below):

| Field | Meaning |
| --- | --- |
| Namn | E.g. "Nyhetsbrev – algamo.se". New contacts get it as their data source detail. |
| Samtyckestext | The checkbox text. New endpoints start with a fictional default to edit. Each change bumps the version; old consents keep the text they were given with. |
| Mall för bekräftelsemejl | The ESP's double-opt-in template (Brevo: the template id, a number). |
| Sida efter bekräftelse | The website's "Tack, nu är du anmäld" page the ESP redirects to after the click (https only). |
| Aktiv | An inactive endpoint answers 404, exactly like an unknown one. |

```
GET   /api/o/{org_slug}/settings/newsletter/signup-endpoints
POST  /api/o/{org_slug}/settings/newsletter/signup-endpoints                 {endpoint, secret}
PATCH /api/o/{org_slug}/settings/newsletter/signup-endpoints/{id}
POST  /api/o/{org_slug}/settings/newsletter/signup-endpoints/{id}/rotate-secret {endpoint, secret}
GET   /api/o/{org_slug}/settings/newsletter/signup-endpoints/{id}/signups     (the last 50)
```

Admins only (`org.settings.update`). The endpoint's address is in `endpoint.url`. Its
**secret** is in the answer of the create and of "Skapa ny hemlighet" **only**: the CRM
keeps it encrypted (it computes the signature itself, so it cannot keep a hash) and never
shows, logs or exports it again. After "Skapa ny hemlighet" the old secret keeps working
for 24 hours, then only the new one does. Changes are in the endpoint's history and the
audit log; the secret never is.

The signup log shows each signup's time, status, reason and contact, never an address:

| Status | Meaning |
| --- | --- |
| `received` | Stored; processed within seconds. |
| `doi_started` | The ESP was asked to send the confirmation email. |
| `confirmed` | The person confirmed, or was already a subscriber (no new email then). |
| `expired` | Not confirmed within 7 days. |
| `rejected` | Went nowhere: `honeypot`, `invalid_email`, `rate_limited` (a sixth signup for the address within the hour) or `consent_text_version`. |
| `failed` | `esp_not_connected`, or the ESP refused (`esp:<code>`) or was down after three attempts. |

The secret lives only in the server configuration on both sides (an environment variable
or `.env`, never committed, R2). **Never call the endpoint from the browser:** the form
posts to the website's own backend, which signs the request and forwards it.

## The request

```
POST /api/public/newsletter/signup/{endpoint_id}
Content-Type: application/json
X-Algamo-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256(secret, "<t>." + raw body)>
```

The signature is the same scheme as the website forms
([inbound-forms.md](inbound-forms.md)):

- **The signature covers the exact bytes sent.** Serialize the JSON once and sign and send
  those same bytes.
- **`t` must be within 5 minutes of the CRM's clock.**
- **The body is at most 8 KB.**
- **At most 30 verified requests a minute per endpoint**, and 300 a minute per IP prefix
  before the signature is checked. Beyond that the answer is 429 with `Retry-After`.

### Body

Unknown fields are ignored.

| Field | Type | Notes |
| --- | --- | --- |
| `submission_id` | string, 1–200, required | The website's own id for this signup. Sending it again changes nothing. |
| `email` | string, required | |
| `first_name`, `last_name` | string, up to 100 | For a new contact and the ESP contact. |
| `company` | string, up to 200 | Sent to the ESP only; the CRM does not create a company. |
| `consent_given` | `true`, required | Anything else is 422. |
| `consent_text_version` | integer, required | The endpoint's current or previous version, else 422. |
| `form_url`, `submitted_at` | string | |
| `client_ip`, `user_agent` | string | The visitor's, forwarded by the website's server. Kept only when the organization stores consent IP addresses. |
| `honeypot` | string | Must be empty. A filled-in one is answered like any signup and stored as `rejected`. |

### Answers

| Status | Body | When |
| --- | --- | --- |
| 202 | `{"status": "received"}` | Every signed, well-formed signup: a new address, a subscriber, a suppressed or an invalid address, a repeat, a honeypot hit. The answer never tells whether an address is subscribed. |
| 401 | `{"error": {"code": "unauthorized"}}` | Missing or wrong signature, or a stale timestamp. The answer never says which. |
| 404 | `{"error": {"code": "not_found"}}` | Unknown or inactive endpoint. |
| 413 | `{"error": {"code": "payload_too_large"}}` | Body over 8 KB. |
| 422 | `{"error": {"code": "invalid_payload", "fields": ["consent_given"]}}` | Names the invalid fields, never their values. |
| 429 | `{"error": {"code": "rate_limited"}}` | See the limits above. |

Retry a 5xx or 429 with the **same** `submission_id`.

## What the CRM does with a signup

- It looks for the contact by **any** of their addresses. If there is none, it creates one
  with the data source "Webbformulär" (the endpoint's name as the detail) and the legal
  basis "Samtycke", in no pipeline and with no change to its outreach status. The history
  says "Anmälan till nyhetsbrevet". An existing contact changes only by the new consent.
- **An address that is already a confirmed subscriber** changes nothing, and the ESP sends
  no new email.
- **A suppressed address** (an earlier opt-out, bounce or complaint) still gets the
  confirmation email: this is the person's own explicit request. The suppression is lifted
  only when the confirmation arrives, never by the signup.
- A new signup for an address with an unconfirmed one replaces it.

**Expiry (hourly job):** an unconfirmed double opt-in expires after 7 days. A contact the
signup created is erased 30 days on if it was never confirmed and nobody worked with it
(no company, deal, quote, note, task, email, tag, follow-up, form submission or change
by a member): data minimisation, GDPR art. 5.1.e. The erasure goes through the ordinary erasure
cascade (#116) with the reason "unconfirmed_signup_purge", so it is audited like every
erasure, and it adds no suppression: the person can sign up again.

## Signing: examples

All values below are fictional. With the secret `exempelhemlighet`, the timestamp
`1767225600` and the body
`{"submission_id":"nl-1","email":"anna@example.com","consent_given":true,"consent_text_version":1}`,
the signature is
`c64848e8f4ed5a594b4b1e383ca7da5ae427a62419e8ae493f1d502edba13a7f`
(`tests/unit/test_newsletter_signup.py` checks it).

### Python

```python
import hashlib
import hmac
import json
import os
import time

import httpx

ENDPOINT = os.environ["CRM_NEWSLETTER_SIGNUP_URL"]  # https://<crm>/api/public/newsletter/signup/<id>
SECRET = os.environ["CRM_NEWSLETTER_SIGNUP_SECRET"]


def send(signup: dict) -> httpx.Response:
    body = json.dumps(signup, ensure_ascii=False).encode("utf-8")
    t = int(time.time())
    digest = hmac.new(SECRET.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    return httpx.post(
        ENDPOINT,
        content=body,
        headers={"Content-Type": "application/json", "X-Algamo-Signature": f"t={t},v1={digest}"},
        timeout=10,
    )


send(
    {
        "submission_id": "nl-2027-03-01-0001",
        "email": "anna@example.com",
        "first_name": "Anna",
        "last_name": "Exempel",
        "consent_given": True,
        "consent_text_version": 1,
        "form_url": "https://www.example.com/nyhetsbrev",
        "submitted_at": "2027-03-01T10:15:00+01:00",
        "client_ip": "203.0.113.7",
        "user_agent": "Mozilla/5.0 (exempel)",
        "honeypot": "",
    }
)
```

### Node

```js
import crypto from 'node:crypto';

const ENDPOINT = process.env.CRM_NEWSLETTER_SIGNUP_URL;
const SECRET = process.env.CRM_NEWSLETTER_SIGNUP_SECRET;

export async function send(signup) {
  const body = JSON.stringify(signup);
  const t = Math.floor(Date.now() / 1000);
  const digest = crypto.createHmac('sha256', SECRET).update(`${t}.${body}`).digest('hex');
  return fetch(ENDPOINT, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Algamo-Signature': `t=${t},v1=${digest}` },
    body,
  });
}

await send({
  submission_id: 'nl-2027-03-01-0002',
  email: 'anna@example.com',
  first_name: 'Anna',
  consent_given: true,
  consent_text_version: 1,
  honeypot: '',
});
```

## Not supported

Signups through the ESP's own hosted forms: they bypass the CRM's consent record (the ADR
in #140 says so). Preference centres with several topics come later.
