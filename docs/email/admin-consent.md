# Admin consent for locked-down Microsoft 365 tenants

Universities and other strict tenants do not let users consent to `Mail.ReadWrite` themselves: the user sees **Need admin approval**. Some tenants block user consent entirely, which also stops sign-in. The CRM never sends email (R1, [never-send.md](never-send.md)), so it cannot ask IT itself. It prepares a link and a message, and the member passes them on (#71).

Code: `src/crm/mail/admin_consent.py` (AADSTS mapping, URL, signed state, the `mail_tenant_consents` rows), `src/crm/api/mail_admin_consent.py` (endpoints). The page for IT administrators about sign-in is [entra-admin-consent.md](../entra-admin-consent.md).

## What the member sees

1. "Anslut Outlook" ends at Microsoft with an error. The connect callback (`/api/mail/microsoft/callback`) reads the AADSTS number, never the description:

   | AADSTS | Reason code | Extra text on the page |
   |:--|:--|:--|
   | `65001` | `consent_required` | |
   | `90094` | `admin_approval_required` | |
   | `90095` | `request_sent` | "En begäran har skickats till din IT-avdelning. Du får besked från Microsoft när den är godkänd." |
   | `50105` | `not_assigned` | "IT behöver även tilldela appen till dig och dina kollegor." |

   A mailbox that was already waiting for the user (`needs_reauth`) becomes `consent_required` with the reason code as `status_reason`. A working mailbox and a personal Microsoft account are left alone. `AADSTS65004` (the user declined) and a plain cancel stay ordinary errors on the E-post page.
2. The browser lands on `/o/{org}/settings/email/admin-consent?reason=<code>`: **Din organisation kräver godkännande av en IT-administratör**. The page lists the permissions, states **Appen ber aldrig om behörighet att skicka e-post.** and offers:
   - **Skapa länk till IT**, with the field **Organisationens domän (t.ex. student.universitet.se)** when the tenant of the member's mailbox is unknown;
   - **Kopiera länk till IT-administratören** and **Kopiera meddelande till IT** (Swedish and English: what the app is, the publisher, the exact delegated permissions, EU hosting, the privacy notice when `PRIVACY_POLICY_URL` is set, and that mail is never sent);
   - **Öppna i e-post** only when the text fits in a `mailto:` URL of 1,800 characters (the bilingual text usually does not).

   A downloadable `.eml` draft is added together with drafts (#74).
3. People who cannot even sign in use the public page `/admin-consent`: the same field, link and message. It stores nothing.

## The link

```
https://login.microsoftonline.com/{tenant id | domain}/v2.0/adminconsent
  ?client_id=...
  &scope=openid email offline_access https://graph.microsoft.com/User.Read https://graph.microsoft.com/Mail.ReadWrite profile
  &redirect_uri=https://crm.algamo.se/api/mail/microsoft/admin-consent/callback
  &state=...
```

- The scopes are `MICROSOFT_MAIL_SCOPES` plus `profile` through `build_scope_param`, so one grant covers sign-in and mail, and a send scope or `.default` can never appear (#68).
- `state` is HMAC-signed with the OAuth state key (`crm.auth.oauth_state`) and valid for 14 days. It is not single-use and not tied to a browser: the administrator is usually not a CRM user. Started inside an organization it names the organization, the requesting member and the consent row; from the public page it names nothing.
- Personal Microsoft accounts never enter the flow: `outlook.com`-style domains and the consumer tenant are refused (`personal_account`).

## The answer

Microsoft redirects the administrator to `GET /api/mail/microsoft/admin-consent/callback` with `admin_consent=True&tenant={tid}` or `error=...`. No session is needed. The callback verifies the state, then for a flow started in an organization opens a transaction with `app.org_id` from the state and the system actor, and stores the outcome. The browser ends on `/admin-consent/result?status=granted|denied|invalid` (plus the domain): **Tack! Älgamo CRM är nu godkänt för {domän}.**

Microsoft's redirect carries no proof (there is no code to redeem), and anyone who holds the link could open the callback URL. A `granted` row is therefore a **hint for the banner**, never an authorization: connecting a mailbox still passes Microsoft's own consent check.

## `mail_tenant_consents`

Org-scoped (RLS, field history, soft delete), written only for flows started inside an organization.

| Column | |
|:--|:--|
| `provider` | `microsoft` |
| `provider_tenant_id` | Entra tenant id; from the member's mailbox, or from the callback |
| `tenant_domain` | the domain the member typed, lower-cased |
| `status` | `requested`, `granted`, `denied` |
| `requested_by_user_id`, `granted_at` | who asked, and when Microsoft reported the approval |

One live row per organization and tenant (until the tenant id is known: per domain). Asking again returns the same row; a `denied` row goes back to `requested`. Two organizations asking for the same tenant have separate rows and never see each other's.

Audit: `mail_tenant_consent.requested` (the member) and `mail_tenant_consent.granted` (actor type `system`, metadata `actor: system:admin-consent`). Metadata holds the provider, tenant id and domain, never a person.

## The banner

**IT har godkänt Älgamo CRM – anslut Outlook nu** with **Anslut Outlook** shows in an organization that has a `granted` row:

- to a member whose mailbox is `consent_required` on that tenant, and
- to the member who asked IT, while they have no mailbox connected.

It disappears when the mailbox is connected. `GET /api/o/{org}/mail/admin-consent` decides (`banner`), so nobody else sees it.

## API

| | |
|:--|:--|
| `GET /api/o/{org}/mail/admin-consent` | page state: reason, whether the tenant is known, scopes, this organization's requests, `banner` |
| `POST /api/o/{org}/mail/admin-consent/link` | `{domain?}` → the link; records the request. Errors: `domain_required`, `invalid_domain`, `personal_account`, `not_configured` |
| `POST /api/public/mail/admin-consent-link` | `{domain}` → the link. Public, `public_default` rate limit, no database access |
| `GET /api/mail/microsoft/admin-consent/callback` | Microsoft's redirect. Public, `public_default` rate limit |

The app registration needs the callback as a redirect URI, and publisher verification makes the consent prompt trustworthy for IT: [entra-app.md](entra-app.md#publisher-verification-checklist).
