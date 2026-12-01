# Entra app registration for mail

Connecting a mailbox (#69) reuses the **sign-in** app registration from #7 ([entra-app-registration.md](../entra-app-registration.md)), so consent and publisher verification happen once. Sign-in asks only for `openid profile email User.Read`. Mail access is requested later, incrementally, when a user presses "Anslut Outlook".

## What the registration must have

- **Supported account types:** accounts in any organizational directory and personal Microsoft accounts (`signInAudience = AzureADandPersonalMicrosoftAccount`), since members may use a university tenant or outlook.com.
- **Platform: Web** (a confidential client with a client secret). Never a SPA redirect URI: SPA refresh tokens last only 24 hours.
- **Redirect URIs:**
  - `https://crm.algamo.se/api/mail/microsoft/callback`
  - the staging host's `/api/mail/microsoft/callback`, if staging exists
  - `http://localhost:5173/api/mail/microsoft/callback` (the Vite dev server proxies `/api` to uvicorn)
  - `https://crm.algamo.se/api/mail/microsoft/admin-consent/callback` (and the staging host's), where Microsoft sends an IT administrator after admin consent (#71, [admin-consent.md](admin-consent.md))
- **Delegated permissions (Microsoft Graph):** `User.Read`, `Mail.ReadWrite`, `offline_access`, `openid`, `email`, `profile`.
- **Never configured:** `Mail.Send`, `Mail.Send.Shared` or any other permission that can send (R1, [never-send.md](never-send.md)). The app also refuses a token whose granted scopes include one, and asks only for the scopes in `src/crm/mail/scopes.py`.
- **Settings:** the same `MICROSOFT_CLIENT_ID` / `MICROSOFT_CLIENT_SECRET` as sign-in, in the server env file only (`.env.example` holds placeholders). Tokens are stored encrypted with `TOKEN_ENCRYPTION_KEYS` ([secrets.md](../secrets.md#keyring)).

## How connecting works

1. "Anslut Outlook" on Inställningar → E-post opens `GET /api/o/{org}/mail/microsoft/connect`. This creates a single-use, signed state (bound to the user and the organization, 10 minutes, PKCE S256) and redirects to `https://login.microsoftonline.com/common/oauth2/v2.0/authorize` with `prompt=select_account` and the user's address as `login_hint`.
2. Microsoft redirects to `/api/mail/microsoft/callback`. The CRM checks the state and that the user is still an active member, then redeems the code. It refuses a send scope ("Appen har fått behörighet att skicka e-post …"), a token without `Mail.ReadWrite`, and an account without an Exchange Online mailbox ("Kontot saknar en Outlook-brevlåda"). It stores the account, the encrypted tokens and a link to this organization only.
3. Another organization of the same user gets the mailbox only after "Använd i {organisation}" there (no new consent).

## Publisher verification checklist

Since November 2020, users in other tenants often cannot consent to a multitenant app that is not publisher-verified, and IT departments hesitate to approve one. Verification is a manual step for the owner; it is tracked in the table below and cannot be automated.

1. A Microsoft AI Cloud Partner Program account for Älgamo Software AB (Partner One ID).
2. The app is registered in Älgamo's Entra work tenant (not a personal account).
3. Publisher domain `algamo.se` on the app registration (Branding & properties), matching the domain verified in Partner Center.
4. MFA on the admin account that performs the verification.
5. Mark the app as verified (Branding & properties → Publisher verification → add the Partner One ID), then open the consent prompt and confirm it shows the verified badge.

Members whose tenant requires admin approval get a ready-made link and message for their IT department: [admin-consent.md](admin-consent.md). The page about sign-in consent is [entra-admin-consent.md](../entra-admin-consent.md).

## Manual check (record the date)

| Check | Result | Date |
|:--|:--|:--|
| Configured permissions are exactly the list above (no send permission) | | |
| An Entra work account (Älgamo tenant) connects | | |
| A personal outlook.com account connects | | |
| The admin consent callback is a registered redirect URI (#71) | | |
| Publisher verification is complete and the consent prompt shows the verified badge (#71) | | |
