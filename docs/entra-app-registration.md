# Entra ID app registration (Sign in with Microsoft)

How the Microsoft app registration for Älgamo CRM is set up. The code side is in `src/crm/auth/microsoft.py` (scopes, authorize URL, ID token validation), `src/crm/auth/oauth_state.py` (signed single-use state, PKCE) and `src/crm/api/auth_microsoft.py` (endpoints). Admins of other organizations get [entra-admin-consent.md](entra-admin-consent.md).

## Registration

Registered once, by the owner, in Älgamo's Entra work tenant (portal: **Microsoft Entra admin center → App registrations → New registration**).

| Setting | Value |
|:--|:--|
| Name | Älgamo CRM |
| Supported account types | Accounts in any organizational directory and personal Microsoft accounts (`signInAudience: AzureADandPersonalMicrosoftAccount`) |
| Platform | **Web** (confidential client). PKCE (S256) is used on top of the client secret. |
| Redirect URIs | `http://localhost:5173/api/auth/microsoft/callback` (dev, through the Vite proxy), `https://crm.algamo.se/api/auth/microsoft/callback`, plus the staging host if one exists. **No wildcards.** |
| Front-channel logout URL, implicit grant | none / off |
| Publisher domain | `algamo.se` (Branding & properties → verify with a DNS TXT record) |

The redirect URI the app sends is always `APP_BASE_URL` + `/api/auth/microsoft/callback`, so `APP_BASE_URL` must match one of the registered URIs exactly.

### API permissions

Delegated Microsoft Graph permissions, **exactly**:

| Permission | Why |
|:--|:--|
| `openid` | sign-in |
| `profile` | name in the ID token |
| `email` | the email claim, matched against existing CRM users |
| `User.Read` | standard sign-in permission; lets a strict tenant use user consent |

**Never add `Mail.Send` or any other send permission (hard rule R1).** The mail epic later adds `offline_access` and `Mail.ReadWrite` (drafts only) through incremental consent; the scope builder rejects every scope in `FORBIDDEN_MAIL_SCOPES` at runtime, `.default` included.

### Token configuration

Optional ID token claims:

- `email`
- `xms_edov` (email domain owner verified). The CRM links an unknown Microsoft account to an existing user only when the email is verified: `xms_edov` true, or a personal Microsoft account (tenant `9188040d-6c67-4c5b-b112-36a304b66dad`). `preferred_username` is never used.

### Client secret

**Certificates & secrets → New client secret**, lifetime at most 24 months. The value goes only into `/etc/crm/crm.env` on the server and the local `.env` (`MICROSOFT_CLIENT_SECRET`), never into the repository, an issue or a screenshot. Record the expiry date in [operations.md](operations.md#microsoft-client-secret) and rotate before it expires (see [secrets.md](secrets.md)).

## Configuration

```
MICROSOFT_CLIENT_ID=<Application (client) ID>
MICROSOFT_CLIENT_SECRET=<secret value>
MICROSOFT_AUTHORITY=https://login.microsoftonline.com/common
```

With both id and secret set, `/api/auth/options` reports `microsoft: true` and the login page shows "Logga in med Microsoft". Without them the button is hidden and `/api/auth/microsoft/start` returns to `/login?error=microsoft_unavailable`.

## How sign-in works

1. `GET /api/auth/microsoft/start?return_to=/companies` stores a state row (`oauth_states`: SHA-256 of a random nonce, PKCE verifier, `return_to`, expires in 10 minutes), sets the httponly `crm_oauth` cookie with the nonce and redirects to Microsoft with `scope=openid profile email User.Read`, `code_challenge_method=S256`, `response_mode=query`, `prompt=select_account` and a signed `state`.
2. `GET /api/auth/microsoft/callback?code&state` verifies the state signature (HMAC-SHA256 with `SESSION_SECRET`), checks that the `crm_oauth` cookie matches, and marks the row used (single use). It redeems the code with the PKCE verifier and validates the ID token: signature against Microsoft's JWKS (cached, refetched on key rollover), `aud` = client id, `iss` = `https://login.microsoftonline.com/{tid}/v2.0` for the token's own `tid`, `exp` and `nonce`. Access and refresh tokens are discarded.
3. The account is matched (`user_identities`, unique per tenant id + object id). A known identity signs in its user. An unknown one is linked only through a verified email that matches an existing, active CRM user; otherwise sign-in is denied. **There is no self-signup.**
4. A session is created as for password login (#8) and the browser lands on `return_to` (a same-origin path, otherwise `/`).

Failures go to `/login?error=<code>`: `no_account`, `consent_required`, `unverified_email`, or a generic message for anything else (`state_invalid`, `inactive`, `microsoft_failed`, `microsoft_unavailable`). Microsoft's error descriptions are never shown.

Auth events (`auth.sign_in`, `auth.sign_in_denied` with a reason, `auth.identity_linked`) carry the user id only, never the email.

## Checking the registration

- **API permissions** lists exactly the four delegated permissions above and no `Mail.*` permission.
- **Branding & properties** shows publisher domain `algamo.se`.
- Sign in locally once and decode the ID token **locally** (never paste a real token anywhere): it contains `email` and `xms_edov`.
