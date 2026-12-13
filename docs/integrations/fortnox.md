# Fortnox (read only)

Älgamo Software AB invoices Attestro customers from its own Fortnox. The CRM reads Fortnox customers (#130) and invoices (#131) to show which companies are paying customers, on which plan and since when. This page covers the connection itself (#129): the app registration, the OAuth flow, the tokens, the read-only client and the flag.

**Älgamo's organization only.** Fortnox is behind the flag `integrations.fortnox_enabled`, which only the platform admin can turn on. Every other organization gets 404 on every Fortnox route, even by direct URL, and never sees the page.

**Read only.** The CRM never writes to Fortnox. Fortnox's scopes always grant read and write ("it is not possible to only have read access through the API", [scopes](https://www.fortnox.se/developer/guides-and-good-to-know/scopes)), so the CRM enforces read-only in code: `FortnoxClient` has GET methods only, and its transport refuses any other method with `FortnoxWriteForbidden` before the request leaves the process (`tests/unit/test_fortnox_client_readonly.py`).

Facts below were checked on Fortnox's developer site on **2026-12-12**. Check them again before relying on a number.

## 1. Register the integration (once, by hand)

1. Fortnox adds the Developer Portal to the company for free ([checklist](https://www.fortnox.se/developer/checklist)). Create a **separate** integration for the CRM there. Never reuse the client credentials of another Älgamo product (Attestro has its own).
2. Redirect URI: `https://crm.algamo.se/api/integrations/fortnox/callback`.
3. Scopes: `companyinformation`, `customer`, `invoice`, `article`.
4. Put the client id and secret in the production server's env file only ([secrets.md](../secrets.md)):

   ```
   FORTNOX_CLIENT_ID=<from the Developer Portal>
   FORTNOX_CLIENT_SECRET=<from the Developer Portal>
   ```

   Restart `crm-api` and `crm-worker`. Staging stays without them: there, "Anslut Fortnox" answers `not_configured`.

### Licences and publishing

- **No partner agreement and no publishing are needed** for an integration used only by one's own company. The partner agreement and Fortnox's review apply to publishing in the marketplace. A hidden, unpublished integration can be found by its client id, which "is preferable for private integrations that are not published" ([developer portal](https://www.fortnox.se/developer/developer-portal), [checklist](https://www.fortnox.se/developer/checklist)).
- **Älgamo's Fortnox needs an integration licence**: "En företagare som vill koppla på din integration behöver en integrationslicens för koppling till sitt Fortnox" ([integrationspartner](https://www.fortnox.se/om-fortnox/partners/integrationspartner)). The price list shows "Integration – 209 kr/mån – Obegränsat antal integrationer" ([prislista](https://www.fortnox.se/produkt/prislista)). Without it the connection fails with "Fortnox nekade åtkomst" (`license_missing`).
- Each scope needs a matching licence on the account: `customer`, `invoice` and `article` need Kundfaktura or Order ([scopes](https://www.fortnox.se/developer/guides-and-good-to-know/scopes)).

## 2. Turn it on and connect

1. The platform admin turns the flag on: `PUT /api/admin/organizations/{org_id}/integrations/fortnox` with `{"enabled": true}`. This is audited (`fortnox.enabled`) and in the organization's field history (`settings.integrations`).
2. An admin of the organization opens **Inställningar → Fortnox** and clicks **Anslut Fortnox**.
3. The CRM redirects to `https://apps.fortnox.se/oauth-v1/auth` with `client_id`, `redirect_uri`, `scope`, `state`, `access_type=offline`, `response_type=code` and PKCE (`code_challenge`, S256) ([authorization code](https://www.fortnox.se/developer/authorization/get-authorization-code)). `state` is the signed, single-use state of #7: HMAC-signed, bound to the user, the organization and the browser (cookie), expiring after 10 minutes. A tampered, replayed or expired state is refused and nothing is stored.
4. The callback checks again that the user is still an admin and the flag is still on, exchanges the code at `https://apps.fortnox.se/oauth-v1/token` with HTTP Basic auth ([access token](https://www.fortnox.se/developer/authorization/get-access-token)), and reads `GET https://api.fortnox.se/3/companyinformation` (`CompanyName`, `OrganizationNumber`). The page then shows "Ansluten till {Företagsnamn} ({org.nr})", so the admin can confirm it is the right company.

Connect, disconnect, the flag and a failed refresh are in the audit log (`fortnox.*`) with actor and time; the connection's status, company and last error are in its field history.

## 3. Tokens

| | Lifetime | Source |
|:--|:--|:--|
| Authorization code | 10 minutes | [authorization](https://www.fortnox.se/developer/authorization) |
| Access token | 1 hour (`expires_in: 3600`) | [authorization](https://www.fortnox.se/developer/authorization) |
| Refresh token | 45 days, **single use**: "a new Refresh Token is also created. The old Refresh Token then becomes invalid." API calls do not extend either lifetime. | [authorization](https://www.fortnox.se/developer/authorization), [45 days](https://www.fortnox.se/developer/blog/a-slight-adjustment-to-lifetime-of-refresh-tokens) |

- Both tokens are stored in `integration_connections`, encrypted with the shared keyring (#108) and bound to their row and column. They are never in a response, a log line, the audit log or the field history. `crm secrets-reencrypt` rotates them.
- **One refresh at a time.** No grace period for reusing an old refresh token is documented, and Fortnox's FAQ says an "Invalid refresh token" means it was already used or has expired ([FAQ](https://www.fortnox.se/developer/faq)). So every refresh locks the connection's row (`SELECT … FOR UPDATE`), checks the expiry again after the lock, and stores the new pair in the same transaction. This holds across the API and the worker (`crm.integrations.fortnox.tokens`).
- **Daily keep-alive.** The worker job `fortnox_tokens` (04:17 Europe/Stockholm) refreshes every active connection, so the 45-day refresh token never runs out while #130 and #131 are idle. The page warns when no refresh has succeeded for 7 days.
- **Refused refresh.** `invalid_grant` sets the connection to `auth_failed` (as the system actor) and the page shows "Fortnox-anslutningen har gått ut – anslut igen". Network errors and 5xx change nothing; the next run tries again.
- **Disconnect** ("Koppla från Fortnox") deletes both tokens, sets `disconnected`, and asks Fortnox to revoke the refresh token (`POST https://apps.fortnox.se/oauth-v1/revoke`, best effort: the page is labelled for older tokens, [revoke](https://www.fortnox.se/developer/authorization/revoke-access-token)). Data synced by #130 and #131 stays with its history.

A Fortnox **service account** (`account_type=service` and the client-credentials grant) would avoid refresh tokens altogether ([client credentials](https://www.fortnox.se/developer/authorization/get-access-token-using-client-credentials)). It is not used yet: it needs the service account enabled for the integration in the Developer Portal and a system administrator of the Fortnox company to authorize it. Worth revisiting if the refresh tokens cause trouble.

## 4. The client

- `FortnoxClient(access_token)` calls `https://api.fortnox.se/3/...` with `Authorization: Bearer` ([requests](https://www.fortnox.se/developer/authorization/make-request)).
- **Rate limit:** 25 requests per 5 seconds (300 a minute) per client and company, a sliding window; exceeding it answers 429 ([rate limits](https://www.fortnox.se/developer/guides-and-good-to-know/rate-limits-for-fortnox-api)). The client keeps to 24 per 5 seconds and retries a 429 with backoff (no `Retry-After` is documented; one is honoured if sent).
- **Pages:** `paginate(path, key)` follows `MetaInformation.@TotalPages` with `limit=500` (the maximum, [parameters](https://www.fortnox.se/developer/guides-and-good-to-know/parameters)) and stops after one page when `MetaInformation` is missing.
- **Errors:** Fortnox reports a failed authentication as **403** with an `ErrorInformation` code (2000310, 2000311, 2003275), not 401 ([errors](https://www.fortnox.se/developer/guides-and-good-to-know/errors), [responses](https://www.fortnox.se/developer/guides-and-good-to-know/responses)). The client maps those to `unauthorized` (refresh and try once more) and other 403s to `forbidden` (a missing scope or licence). Error keys are matched case-insensitively, because the guide and the OpenAPI spec disagree on their case.

## 5. Data and GDPR

Fortnox is a Swedish company and says personal data is "huvudsakligen" processed and stored in Sweden, with some cloud services in the EU/EEA ([privacy notice](https://apps.fortnox.se/api/eula/document-v1/user), section 10). Fortnox is Älgamo's own accounting system, not a sub-processor of the CRM: the CRM only reads Älgamo's own customer and invoice data from it, for Älgamo's own organization.
