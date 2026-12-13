# ADR 0003: Newsletter email service (ESP)

- **Status:** Accepted: Brevo, chosen by the owner on 2026-12-13
- **Date:** 2026-12-12
- **Issue:** #140

## Context

The newsletter (Later) is sent from an EU email-marketing service (ESP), never from the CRM ([R1](../hard-rules.md#r1-never-send-email)). A human writes the newsletter and presses Send in the ESP. The CRM's part:

- sync audiences and segments to the ESP (#141);
- receive unsubscribes, bounces and complaints back, by webhook and by a nightly reconciliation (#142);
- register signups from algamo.se so that **the ESP** sends the double-opt-in (DOI) confirmation (#143).

The ESP stores contact data for Älgamo and, later, for partner organizations, so it is a **sub-processor** ([legal/underbitraden.md](../legal/underbitraden.md)) and must be in the EU ([R6](../hard-rules.md#r6-eu-only)). The newsletter goes out from its own subdomain ([newsletter/sending-domain.md](../newsletter/sending-domain.md)).

**Requirements**

1. A company and contact-data hosting in the EU, and a DPA. Sub-processors outside the EEA are a minus; anything that leaves the EU needs SCCs.
2. DOI via the API: the CRM adds a contact as unconfirmed and the ESP sends the confirmation, with a Swedish template and our redirect URL.
3. Webhooks for unsubscribe, hard bounce, spam complaint and DOI confirmation, and how they are authenticated.
4. An API to list unsubscribed or blocklisted contacts since a time, for the nightly reconciliation.
5. API keys that can be **restricted** to contacts and lists, with no campaign or transactional send rights. Where they cannot, the CRM's own allowlist must carry the whole guarantee.
6. A custom sending domain with aligned DKIM, and a custom return-path or bounce domain.
7. One-click unsubscribe (RFC 8058) and Swedish unsubscribe and preference pages.
8. Price at about 500 and 5,000 contacts, and the free tier's limits.

All facts below were checked on the vendors' own sites on **2026-12-12**. Prices exclude VAT and change: check them again before buying.

## Options considered

### 1. Brevo (Brevo SAS, France)

- **EU and DPA:** a French SAS in Paris under French law; a Swedish customer contracts with it ([terms](https://www.brevo.com/legal/termsofuse/), §1.1 and §16). Contact data is hosted in the EU: OVH in France (and Germany, per the help article) and Google Cloud in Belgium ([data storage location](https://help.brevo.com/hc/en-us/articles/360001005510-Data-storage-location); the DPA annex lists OVH France only). The DPA is Appendix 3 of the terms, click-through, with 30 days' notice of new sub-processors ([DPA](https://help.brevo.com/hc/en-us/articles/15403782599570-Where-can-I-find-the-Data-Processing-Agreement-DPA)).
  - **Outside the EEA:** the core sub-processors include Cloudflare (CDN/WAF, USA), Zendesk (support, USA) and Omni (dashboards, US company, EU servers), and group companies Brevo Inc. (USA) and Brevo CRM Solutions (India) do customer care and maintenance on the EU-hosted data. Optional features (SMS, AI, landing pages) add more US sub-processors; we would use none of them. The DPA's §9 says transfers use SCCs and supplementary measures and may rely on the EU–US Data Privacy Framework, but the SCC text is not attached to the DPA ([terms](https://www.brevo.com/legal/termsofuse/), Appendix 3 §9 and Annex 2).
- **DOI via API: yes, per call.** `POST /v3/contacts/doubleOptinConfirmation` takes `email`, `includeListIds`, `templateId` (our own DOI template, which can be Swedish and must contain `{{ params.DOIurl }}`), `redirectionUrl` and `attributes`. Brevo sends the email; after the click the contact joins the lists. The link expires after 30 days ([create DOI contact](https://developers.brevo.com/reference/create-doi-contact), [DOI help](https://help.brevo.com/hc/en-us/articles/208733449-Double-opt-in-DOI-What-it-is-and-how-to-track-user-sign-ups)).
- **Webhooks:** marketing events include `unsubscribed`, `hardBounce`, `softBounce`, `spam`, `listAddition`, `contactUpdated` and `contactDeleted`. There is **no DOI-confirmed event**; confirmation should show as `listAddition` to the DOI lists (an inference, not documented). Authentication is basic auth, a bearer token or custom headers, plus Brevo's published IP ranges to allowlist on our side; **no HMAC signature is documented** ([marketing webhooks](https://developers.brevo.com/docs/marketing-webhooks), [secured webhooks](https://developers.brevo.com/docs/secured-webhooks), [IP ranges](https://help.brevo.com/hc/en-us/articles/15127404548498-Brevo-IP-ranges-List-of-publicly-exposed-services)).
- **Reconciliation:** no direct "unsubscribed since" list. Options: `GET /v3/contacts?modifiedSince=…` filtered on `emailBlacklisted` in the response, or an async export (`POST /v3/contacts/export` with `actionForContacts: "unsubscribed"` and `modifiedSince`, CSV via `notifyUrl`, `disableNotification: true`). `modifiedSince` matches any change to the contact, so it over-selects, which is harmless ([get contacts](https://developers.brevo.com/reference/get-contacts), [contact export](https://developers.brevo.com/reference/request-contact-export)).
- **Restricted keys: yes.** An API key is "Restricted" or "Full", with None/Read/All per resource. The CRM's key can have Email campaigns = None, Transactional email = None, SMS/WhatsApp = None, Contacts = All, Webhooks = read/write. Keys can expire and are turned off after 90 unused days; an IP allowlist is available. OAuth machine-to-machine tokens with path scopes are an alternative ([API key permissions](https://help.brevo.com/hc/en-us/articles/40158277171474-About-API-key-permissions), [OAuth scopes](https://developers.brevo.com/docs/oauth-scopes), [IP security](https://developers.brevo.com/docs/ip-security)). One developer page still calls an API key "all-access" ([OAuth M2M](https://developers.brevo.com/docs/oauth-m2m-authentication)); the help center (updated November 2026) documents the restrictions. Verify in the dashboard.
- **Sending domain:** DKIM on our domain aligns with the From domain. A "branded subdomain" replaces Brevo's return-path and tracking domains, which gives SPF alignment too, but it is "gradually rolled out and not yet available to all users". No plan restriction is documented ([domain authentication](https://help.brevo.com/hc/en-us/articles/12163873383186-Authenticate-your-domain-with-Brevo-Brevo-code-DKIM-DMARC), [branded subdomains](https://help.brevo.com/hc/en-us/articles/35946791638802-FAQs-About-branded-subdomains)).
- **Unsubscribe:** one-click unsubscribe per RFC 8058 is handled automatically on all plans ([sender requirements](https://help.brevo.com/hc/en-us/articles/14925263522578-Comply-with-Gmail-Yahoo-and-Microsoft-s-requirements-for-email-senders), [list-unsubscribe FAQ](https://help.brevo.com/hc/en-us/articles/19100260472850-FAQs-About-list-unsubscribe-and-list-help-headers-in-emails)). Unsubscribe pages are fully editable per language, so Swedish is possible; the link always goes to a Brevo-hosted page ([custom unsubscribe page](https://help.brevo.com/hc/en-us/articles/208772629-Customize-an-unsubscribe-page-to-integrate-into-your-email-campaigns)).
- **Price:** priced by monthly email volume, with a contact cap per tier. About 500 contacts: Starter €7/month or Standard €15/month (5,000 emails; Starter shows "Sent with Brevo" unless a €9 add-on is bought). About 5,000 contacts needs the 20,000-email tier: about €28 (Starter) or €55 (Standard) a month, calculated from the published tier prices. Free: 300 emails/day, 1 user. The API and webhooks are on all plans ([pricing](https://www.brevo.com/pricing/), [features](https://www.brevo.com/pricing/see-all-features/)). The EUR figures come from Brevo's machine-readable price list dated 2026-09-29; the page showed USD to our fetch.

### 2. MailerLite (MailerLite Limited, Ireland)

- **EU and DPA:** customers with an EEA billing address contract with MailerLite Limited in Dublin; others with MailerLite, Inc. (USA) ([terms](https://www.mailerlite.com/legal/terms-of-service), clause 29.1). Data for the current platform is on Google Cloud in the Netherlands, "including backups" ([is my data safe](https://www.mailerlite.com/help/is-my-data-safe-with-mailerlite)). The DPA is part of the terms and lists only two sub-processors, both in the EEA: Google Cloud EMEA (Ireland) and the parent company Vercom S.A. (Poland) ([DPA](https://www.mailerlite.com/legal/data-processing-agreement), Annex 4).
  - **But:** the SCCs in the DPA (Annex 3) name **MailerLite, Inc. (USA) as the data importer**, §13.1 allows processing "anywhere in the world" where MailerLite or its affiliates operate, and MailerLite, Inc. is certified under the Data Privacy Framework ([privacy policy](https://www.mailerlite.com/legal/privacy-policy)). The optional AI tools send content to OpenAI, which is not in Annex 4 ([AI policy](https://www.mailerlite.com/legal/ai-policy)). The public [GDPR page](https://www.mailerlite.com/gdpr-compliance) says all sub-processors are in the EU, which does not match the DPA.
- **DOI via API: account-wide only.** `POST /api/subscribers` creates the subscriber; whether it starts as unconfirmed and gets a confirmation email depends on the account setting "Double opt-in for API and integrations", and the `double_optin` parameter is "ignored for most API tokens". The same DOI email goes to every API signup; editing it is paid-only. **No redirect URL** for API confirmations is documented, and there is no per-call template ([subscribers API](https://developers.mailerlite.com/api/subscribers), [DOI help](https://www.mailerlite.com/help/how-to-use-double-opt-in-when-collecting-subscribers)). The docs also disagree on whether `status: unconfirmed` re-sends DOI to an existing unsubscribed subscriber.
- **Webhooks:** `subscriber.unsubscribed`, `subscriber.bounced` (hard or soft not stated), `subscriber.spam_reported`, and `subscriber.updated` / `subscriber.active` on confirmation. Each request carries a **`Signature` header: HMAC-SHA256** of the payload with the webhook's secret. Three retries, after 10, 100 and 1,000 seconds ([webhooks API](https://developers.mailerlite.com/api/webhooks)).
- **Reconciliation:** `GET /api/subscribers?filter[status]=unsubscribed` (or `bounced`, `junk`), with cursor paging. **No "since" filter.** Unsubscribes can be sorted by `-unsubscribed_at` and paged until the last run; bounces and complaints have no such sort and need a full scan ([subscribers API](https://developers.mailerlite.com/api/subscribers)).
- **Restricted keys: no.** No scopes or read-only tokens are documented; a token has the full rights of the user who made it. An IP allowlist is the only restriction ([getting started](https://developers.mailerlite.com/getting-started), [API key help](https://www.mailerlite.com/help/where-to-find-the-mailerlite-api-key-groupid-and-documentation)). The CRM's allowlist would be the only thing between a bug and a campaign send.
- **Sending domain:** domain authentication aligns DKIM; optional "domain alignment" on a subdomain makes it the return-path. Plan requirements are not documented ([authenticate your domain](https://www.mailerlite.com/help/how-to-verify-and-authenticate-your-domain), [domain alignment](https://www.mailerlite.com/blog/domain-alignment)).
- **Unsubscribe:** the one-click header (RFC 8058) is on by default ([list-unsubscribe](https://www.mailerlite.com/help/a-simple-guide-list-unsubscribe-header-and-one-click-unsubscribe)). Unsubscribe pages are localised per campaign language, but Swedish is not confirmed in the docs; the page builder is Comfort/Power only and the preference center is paid-only ([unsubscribe page builder](https://www.mailerlite.com/help/unsubscribe-page-builder), [campaign languages](https://developers.mailerlite.com/api/campaign-languages)).
- **Price:** by subscribers. Free: 250 subscribers, 2,500 emails per 30 days, "limited" API, no editable DOI email. About 500: Comfort $12 or Power $25 a month; about 5,000: Comfort $49 or Power $69 a month ([plans](https://www.mailerlite.com/help/plan-and-billing); figures from MailerLite's own comparison pages [1](https://www.mailerlite.com/omnisend-alternative), [2](https://www.mailerlite.com/kit-alternative), because the [pricing](https://www.mailerlite.com/pricing) calculator did not render). Comfort is the minimum for a Swedish DOI email. Transactional email is a separate product (MailerSend), so a MailerLite token cannot send transactional mail.

No third EU option was added: the issue asks for one only if it is clearly better, and both candidates already cover the feature list; what separates them is key scoping and DOI control, which a third option would need to beat both on.

## Comparison

| | Brevo | MailerLite |
|:--|:--|:--|
| Contracting company | France | Ireland (EEA customers) |
| Contact data | EU (France, Belgium) | EU (Netherlands) |
| Outside the EEA | Support and maintenance from US and Indian group companies; Cloudflare, Zendesk | SCC importer is the US parent; "anywhere in the world" clause |
| DPA | Yes, in the terms; SCCs referenced, not attached | Yes, in the terms, SCCs attached |
| DOI per call, Swedish template, redirect | **Yes** (`templateId`, `redirectionUrl`) | Account-wide email, **no redirect** documented |
| Webhook auth | Bearer token or basic auth + IP ranges; **no HMAC** | **HMAC-SHA256** signature |
| DOI-confirmed event | No (list addition) | `subscriber.updated` / `active` |
| Unsubscribed since T | `modifiedSince` + filter, or export | No since filter; sort by `unsubscribed_at` |
| Key without send rights | **Yes** (restricted keys) | **No** (full-access tokens) |
| Aligned DKIM, custom return-path | Yes; branded return-path still rolling out | Yes |
| One-click unsubscribe, Swedish pages | Yes, editable per language | Yes; Swedish not confirmed, builder paid |
| ~500 / ~5,000 contacts per month | €7–15 / about €28–55 | $12–25 / $49–69 |

## Decision

**Recommendation: Brevo.** Chosen by the owner on 2026-12-13; step 2 of #140 builds the client (`src/crm/esp/`).

- **A key that cannot send.** Brevo is the only option where the ESP itself refuses a campaign or transactional send from the CRM's key. With MailerLite, the CRM's own allowlist would be the only barrier. With Brevo it is the second barrier, which is what R1 wants.
- **DOI under the CRM's control.** Per-call template and redirect URL fit #143 exactly: a Swedish confirmation email and our own landing page, and a partner organization can use its own template id.
- **Cheaper** at both sizes, and API and webhooks on every plan.

What weighs against it, and how the follow-up handles it:

- **Webhooks have no signature.** #142 authenticates them with a long random bearer token per org (stored through the keyring from #108), checks Brevo's published IP ranges, and treats a webhook only as a hint: it re-reads the contact through the API before changing anything, and the nightly reconciliation catches anything missed or forged.
- **Non-EEA access by Brevo's own group companies and US sub-processors**, with SCCs referenced but not attached. MailerLite has a shorter list but also routes transfers through its US parent. The owner should read both DPAs before choosing; this is a legal judgment this ADR does not make.
- **The branded return-path is still rolling out.** Until it reaches the account, DMARC passes on aligned DKIM alone, which meets the Gmail and Yahoo rules ([sending-domain.md](../newsletter/sending-domain.md#gmail-and-yahoo-bulk-sender-checklist)).

Pick MailerLite instead if its HMAC-signed webhooks and shorter sub-processor list matter more than a send-proof key and per-call DOI.

## Consequences

Once the owner picks (step 2 of #140, a separate PR):

- `src/crm/esp/` with the provider-neutral `EspClient` protocol, the chosen provider's client, a fake, and the endpoint allowlist that raises `EspForbiddenEndpoint` before any request leaves the process. `POST /v3/contacts/doubleOptinConfirmation` (Brevo) is the only allowlisted call that makes the ESP send anything: a confirmation the subscriber asked for, never marketing.
- `tests/guards/test_no_esp_send.py` blocks the send endpoints of **both** providers, so switching later cannot slip one in:
  - Brevo: `/v3/emailCampaigns/{id}/sendNow`, `/sendTest`, `/sendReport`, `PUT /v3/emailCampaigns/{id}/status`, campaign create or update with `scheduledAt`, `/v3/smtp/email`, `/v3/smtp/templates/{id}/sendTest`, SMS, WhatsApp and user-invitation sends, and `/v3/events` (can trigger automations) ([endpoint index](https://developers.brevo.com/reference/llms.txt)).
  - MailerLite: `POST /api/campaigns/{id}/schedule`, `POST /api/automations/{id}/test`, automation enable and subscriber-adding endpoints, and `POST /api/batch`, which can wrap any of them ([campaigns](https://developers.mailerlite.com/api/campaigns), [automations](https://developers.mailerlite.com/api/automations), [batching](https://developers.mailerlite.com/api/batching)).
- The CRM's key is created **restricted** (Brevo: Email campaigns, Transactional email, SMS and WhatsApp = None), with an expiry and the server's IP allowlisted. The setup guide in #141 says so.
- Contact exports always pass `disableNotification: true`, and list additions never trigger automations: an automation that emails on "added to list" is set up by a human in the ESP or not at all.
- The ESP is added to [legal/underbitraden.md](../legal/underbitraden.md) and the processing-record template, marked "endast om nyhetsbrev används".
- A partner organization brings its own ESP account, restricted API key and sending domain. Adding the other provider later is one new client file plus allowlist entries.
- **Revisit** if Brevo adds signed webhooks or MailerLite adds scoped tokens, or if either changes where data is processed.
