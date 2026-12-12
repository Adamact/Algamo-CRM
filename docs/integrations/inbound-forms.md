# Inkommande formulär: website forms into the CRM (#123)

A website's "Boka demo" form (or a partner's "Bli sponsor" form) posts each submission to
the CRM, and the CRM turns it into a lead with a reminder to reply within one working day.
This page is for whoever builds the website side, and it describes what the CRM does with
a submission.

**The CRM never e-mails the person who filled in the form.** An automatic "thanks, we will
be in touch" is the website's own job. In the CRM, a member answers from their own mail
client (R1).

## Setting up an endpoint

An admin opens **Inställningar → Inkommande formulär** and chooses **Nytt formulär**:

| Field | Meaning |
| --- | --- |
| Namn | Shown in the history as "Webbformulär: <Namn>", e.g. "Boka demo – exempel.se". |
| Målpipeline, Startsteg | Where new deals go. The start stage defaults to "Ny lead", or else the pipeline's first open stage. Only open stages can be chosen. |
| Ansvarig | Owner of new companies, contacts, deals and follow-ups. If this person leaves the organization, leads go to the first admin and the page says "Ansvarig har lämnat organisationen – välj en ny". |
| Aktiv | An inactive endpoint answers 404, exactly like an unknown one. |

The page then shows the endpoint's **address**,
`https://<crm>/api/inbound/forms/<endpoint id>`, and its **secret** with "Kopiera". The secret
is shown **only once**. The CRM keeps it encrypted (it must compute the signature itself, so
it cannot keep a hash) and never shows, logs or exports it again.

**Skapa ny hemlighet** issues a new secret. The old one keeps working for 24 hours, so the
website can switch over without losing submissions. After that only the new one works.

The secret lives only in the website's server-side configuration (an environment variable
or `.env`, never committed, R2). **Never call the endpoint from the browser:** the form
posts to the website's own backend, which signs the request and forwards it.

## The request

```
POST /api/inbound/forms/{endpoint_id}
Content-Type: application/json
X-Algamo-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256(secret, "<t>." + raw body)>
```

- **The signature covers the exact bytes sent.** Serialize the JSON once and sign and send
  those same bytes.
- **`t` must be within 5 minutes of the CRM's clock.** Keep the website's clock in sync.
- **The body is at most 16 KB.**
- **At most 30 verified requests a minute per endpoint**, and 300 a minute per IP prefix
  before the signature is checked. Beyond that the answer is 429 with `Retry-After`.

### Body

Unknown fields are ignored. Required: `submission_id` and `email`.

| Field | Type | Notes |
| --- | --- | --- |
| `submission_id` | string, 1–200 | The website's own id for this submission. Sending it again returns the first row's id (200) and creates nothing. |
| `submitted_at` | ISO 8601 with time zone | When the person pressed Send. Sets the reply due date; defaults to when the CRM received it. |
| `name` | string | Split at the last space into first and last name. |
| `email` | string | Required, a valid address. |
| `phone` | string | Saved on the contact if the CRM accepts the format, otherwise kept in the note. |
| `company` | string | The company name. |
| `org_number` | string | Organisationsnummer, with or without the dash. |
| `invoices_per_month` | string | The form's option value, kept in the note. |
| `lead_source` | string | `google_search`, `ai_assistant`, `fortnox_marketplace`, `linkedin`, `referral` or `other`. |
| `message` | string, up to 5,000 | |
| `page_url` | string | The page the form was on. |
| `utm` | `{source, medium, campaign}` | |
| `consent` | `{given, text_version}` | Which privacy text the person accepted (GDPR). |

`lead_source` maps 1:1 to the company's **Källa** ("Google-sökning", "ChatGPT eller annan
AI-assistent", "Fortnox marknadsplats", "LinkedIn", "Tips från någon", "Annat"). Any other
value becomes "Annat", and the raw value is kept in the note.

### Answers

| Status | Body | When |
| --- | --- | --- |
| 202 | `{"id": "<uuid>"}` | Stored; it is processed in the background within seconds. |
| 200 | `{"id": "<uuid>"}` | This `submission_id` was already received. |
| 401 | `{"error": {"code": "unauthorized"}}` | Missing or wrong signature, or a stale timestamp. The answer never says which. |
| 404 | `{"error": {"code": "not_found"}}` | Unknown or inactive endpoint. |
| 413 | `{"error": {"code": "payload_too_large"}}` | Body over 16 KB. |
| 422 | `{"error": {"code": "invalid_payload", "fields": ["email"]}}` | Names the invalid fields, never their values. |
| 429 | `{"error": {"code": "rate_limited"}}` | See the limits above. |

Retry a 5xx or 429 with the **same** `submission_id`: the CRM stores it only once.

## Signing: examples

All values below are fictional. With the secret `exempelhemlighet`, the timestamp
`1767225600` and the body `{"submission_id":"demo-1","email":"anna@exempel.test"}`, the
signature is
`3ae20af0b75bda763a9521289a40554b4ae7625f5e5a9eb8354759f5e2b4d6b8`
(`tests/unit/test_inbound.py` checks it).

### Python

```python
import hashlib
import hmac
import json
import os
import time

import httpx

ENDPOINT = os.environ["CRM_INBOUND_URL"]  # https://<crm>/api/inbound/forms/<id>
SECRET = os.environ["CRM_INBOUND_SECRET"]


def send(submission: dict) -> httpx.Response:
    body = json.dumps(submission, ensure_ascii=False).encode("utf-8")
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
        "submission_id": "demo-1",
        "submitted_at": "2027-03-01T10:15:00+01:00",
        "name": "Åsa Öberg",
        "email": "asa.oberg@exempel.test",
        "company": "Exempelbolaget AB",
        "lead_source": "google_search",
        "message": "Vi vill gärna se en demo.",
        "consent": {"given": True, "text_version": "2027-01"},
    }
)
```

### Node

```js
import crypto from 'node:crypto';

const ENDPOINT = process.env.CRM_INBOUND_URL;
const SECRET = process.env.CRM_INBOUND_SECRET;

export async function send(submission) {
  const body = JSON.stringify(submission);
  const t = Math.floor(Date.now() / 1000);
  const digest = crypto.createHmac('sha256', SECRET).update(`${t}.${body}`).digest('hex');
  return fetch(ENDPOINT, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Algamo-Signature': `t=${t},v1=${digest}` },
    body,
  });
}
```

### Verifying (for a test double on the website side)

Recompute the HMAC over `"<t>." + raw body` and compare with `hmac.compare_digest`
(Python) or `crypto.timingSafeEqual` (Node). Refuse a timestamp more than 300 seconds away.
The CRM's own check is `crm.inbound.signature.verify`.

## What the CRM does with a submission

The `process_inbound_submission` job (`crm.inbound.intake`) handles each submission in one
transaction:

1. **Företag.** It matches an existing company by organisationsnummer, then by the
   address's domain (never a free-mail domain such as gmail.com or hotmail.com), then by
   name. Name matching ignores case, accents, the Unicode form and "AB"/"Aktiebolag". Only
   live companies match: anyone can fill in a public form, so it never restores what a
   member deleted (security review 2026-12-12). A company in the Papperskorg that matches
   only by domain or name is left there, and a new one is created; one that holds the
   organisationsnummer keeps it reserved (#34), so the submission is held as "Avvisad" with
   "företaget … ligger i Papperskorgen" until a member restores it and presses "Försök
   igen" (or never). Otherwise a company is created from
   `company`. Without one, a free-mail sender gets "<Namn> (företag saknas)" and the
   follow-up also says "Komplettera företagsuppgifter".
2. **Kontaktperson.** It matches by e-mail address (primary or additional,
   case-insensitive). A contact in the Papperskorg keeps its address reserved (#42) and is
   never restored by a form: the submission is held the same way, with its data, before
   anything is created. Otherwise a contact is created
   with provenance "Webbformulär".
3. **Affär.** It creates "Demo – <Företag>" in the endpoint's pipeline and stage. If the
   contact already has an open deal, no deal is created, the note goes on that deal and
   the submission is "Uppdaterad".
4. **Anteckning** on the deal, contact and company: the message, invoices per month,
   source, page, UTM data and consent version.
5. **Uppföljning** "Svara på demoförfrågan" in "Följ upp idag", due on the next working day
   after the submission in the organization's calendar. Weekends, Swedish holidays and the
   aftnar the organization does not work are skipped, so a request on Thursday 23 December
   is due on Monday 27 December. If the organization has an email template named "Svar på
   demoförfrågan", the draft dialog starts from it.

Every record is written by the KUN services with the actor "Webbformulär: <Namn>", so the
field history and the timeline show where it came from.

**Statuses in "Senaste inskick"** (the last 50 per endpoint):

| Status | Meaning |
| --- | --- |
| Mottagen | Received; the job has not run yet. |
| Skapad | A new deal was created. |
| Uppdaterad | A note was added to the contact's open deal. |
| Dubblett | The same address and message came from this endpoint within 24 hours under another id. Nothing new is created. |
| Avvisad | Refused. "adressen är spärrad efter en GDPR-radering" means the person was erased (#116); they are not re-created, and nothing of the submission is kept. "… ligger i Papperskorgen" means the contact or the company's organisationsnummer is in the Papperskorg: restore it and press "Försök igen" if the lead should come in. |
| Misslyckad | An error. Nothing was saved, the reason is shown, and "Försök igen" runs it again. A submission still "Mottagen" after 10 minutes can be retried too. |

## Privacy and retention

- **The payload is cleared after 90 days.** The `inbound_purge` job runs daily at 03:40
  and audits each run as `inbound.payloads_purged`. What the CRM needs lives on in the
  records it created.
- **An erasure clears the person's payloads at once** (`erase_inbound_data_for_person`).
- **The audit log** records creating and changing an endpoint, renewing its secret,
  retries and purges, with ids only (never a secret). Changes to name, pipeline, stage,
  owner and "Aktiv" are in the endpoint's field history.
- **Isolation.** The public handler learns only the endpoint's organization, through the
  definer function `crm_inbound_endpoint_org`, before it sets that organization's context.
  Everything after that runs under row-level security as `crm_app`. An endpoint of one
  organization never matches or creates records in another.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| 401 on every request | The secret (copied whole, no newline), the clock on the website's server, and that the exact bytes sent are the bytes signed. |
| 401 after "Skapa ny hemlighet" | The old secret stopped working 24 hours after the renewal. |
| 404 | The endpoint id in the address, and that the endpoint is Aktiv. |
| "Misslyckad" with `invalid_field:stage_id` | The start stage was deleted. Choose a new one, then "Försök igen". |
