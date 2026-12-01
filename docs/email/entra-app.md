# Entra app registration for mail

Connecting a mailbox (#69) reuses the **sign-in** app registration from #7 ([entra-app-registration.md](../entra-app-registration.md)), so consent and publisher verification happen once. Sign-in asks only for `openid profile email User.Read`. Mail access is requested later, incrementally, when a user presses "Anslut Outlook".

## What the registration must have

- **Supported account types:** accounts in any organizational directory and personal Microsoft accounts (`signInAudience = AzureADandPersonalMicrosoftAccount`), since members may use a university tenant or outlook.com.
- **Platform: Web** (a confidential client with a client secret). Never a SPA redirect URI: SPA refresh tokens last only 24 hours.
- **Redirect URIs:**
  - `https://crm.algamo.se/api/mail/microsoft/callback`
  - the staging host's `/api/mail/microsoft/callback`, if staging exists
  - `http://localhost:5173/api/mail/microsoft/callback` (the Vite dev server proxies `/api` to uvicorn)
- **Delegated permissions (Microsoft Graph):** `User.Read`, `Mail.ReadWrite`, `offline_access`, `openid`, `email`, `profile`.
- **Never configured:** `Mail.Send`, `Mail.Send.Shared` or any other permission that can send (R1, [never-send.md](never-send.md)). The app also refuses a token whose granted scopes include one, and asks only for the scopes in `src/crm/mail/scopes.py`.
- **Settings:** the same `MICROSOFT_CLIENT_ID` / `MICROSOFT_CLIENT_SECRET` as sign-in, in the server env file only (`.env.example` holds placeholders). Tokens are stored encrypted with `TOKEN_ENCRYPTION_KEYS` ([secrets.md](../secrets.md#keyring)).

## How connecting works

1. "Anslut Outlook" on Inställningar → E-post opens `GET /api/o/{org}/mail/microsoft/connect`. This creates a single-use, signed state (bound to the user and the organization, 10 minutes, PKCE S256) and redirects to `https://login.microsoftonline.com/common/oauth2/v2.0/authorize` with `prompt=select_account` and the user's address as `login_hint`.
2. Microsoft redirects to `/api/mail/microsoft/callback`. The CRM checks the state and that the user is still an active member, then redeems the code. It refuses a send scope ("Appen har fått behörighet att skicka e-post …"), a token without `Mail.ReadWrite`, and an account without an Exchange Online mailbox ("Kontot saknar en Outlook-brevlåda"). It stores the account, the encrypted tokens and a link to this organization only.
3. Another organization of the same user gets the mailbox only after "Använd i {organisation}" there (no new consent).

## Manual check (record the date)

| Check | Result | Date |
|:--|:--|:--|
| Configured permissions are exactly the list above (no send permission) | | |
| An Entra work account (Älgamo tenant) connects | | |
| A personal outlook.com account connects | | |
