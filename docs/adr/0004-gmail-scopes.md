# ADR 0004: Gmail scopes, Google sign-in and Gmail drafts

- **Status:** Accepted 2026-12-14 (the owner accepted it, with `gmail.metadata` for #125; the `gmail.insert` spike below is still not run)
- **Date:** 2026-12-13, accepted 2026-12-14
- **Issue:** #124 (Gmail metadata sync is #125)

## Context

Members of a partner organization may use Gmail or Google Workspace instead of Microsoft 365. They need to sign in with Google and get the same "prepare a draft, a person presses Send" flow as Outlook users. Hard rule [R1](../hard-rules.md#r1-never-send-email) says the CRM never sends email.

With Microsoft, R1 is enforced by permissions: the app asks for `Mail.ReadWrite` (drafts) and never for `Mail.Send` ([never-send.md](../email/never-send.md)). **Gmail has no equivalent:**

- `gmail.compose` is "manage drafts and send email", and `users.drafts.send` accepts `gmail.compose`, `gmail.modify` and `https://mail.google.com/`. Every Gmail scope that can create a draft through the API can also send it ([Gmail scopes](https://developers.google.com/workspace/gmail/api/auth/scopes), [drafts.send](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.drafts/send)).
- `gmail.readonly`, `gmail.metadata`, `gmail.modify` and `gmail.insert` are **restricted** scopes: Google verification plus a yearly CASA security assessment, unless an exemption applies ([restricted-scope verification](https://support.google.com/cloud/answer/13465431)).

Google processes mailbox data outside our EU hosting ([R6](../hard-rules.md#r6-eu-only)). Only what the CRM stores must stay in the EU database; Google is named as a processor in the privacy policy (owner step, see the checklist).

## Options considered

1. **API drafts with `gmail.compose`.** Real drafts in the member's Gmail, like Outlook. Rejected: the same token can send (`drafts.send`, `messages.send`), so R1 would rest on our code alone instead of on the permission. Restricted scope as well.
2. **Real drafts with `gmail.insert`** (`users.messages.insert` with the `DRAFT` label). `gmail.insert` cannot send. Unknown whether Gmail treats an inserted message as a normal, editable and sendable draft (see the spike). Restricted scope, so it needs a verification path.
3. **The Gmail web compose window by URL** (`https://mail.google.com/mail/?view=cm&...`). No scope, no token, plain text only, no attachments, and no draft the CRM can see afterwards. Works for every Google account the browser is signed in to.

## Decision

### Scope policy

- **Allowed:** `openid`, `email`, `profile` for sign-in. `https://www.googleapis.com/auth/gmail.metadata` (headers and labels, no bodies) for #125, and only once a verification path below is in place.
- **Forbidden:** `gmail.send`, `gmail.compose`, `gmail.modify` and `https://mail.google.com/` (they can send). `gmail.readonly` and `gmail.insert` are forbidden unless a later ADR approves them; so are `gmail.settings.basic` and `gmail.settings.sharing`, which can create forwarding rules that pass mail on as the user.

Enforced in code:

- `src/crm/mail/google/scopes.py`: `ALLOWED_GOOGLE_SCOPES`, `FORBIDDEN_GOOGLE_SCOPES` and `assert_granted_google_scopes(scope_string)`, which every Google token response passes through. The send-capable entries come from `crm.security.forbidden_scopes`, the single R1 list. Tested by `tests/unit/test_google_scopes.py`.
- The R1 guardrail (`scripts/guardrails/r1_mail.py`, CI job `guardrails`): any send-capable scope name in code fails (`r1-scope-name`, Gmail and `Mail.Send` alike), any Gmail send call fails everywhere (`r1-send-endpoint`), and the Gmail API fails under `src/` outside `src/crm/mail/google/` (`r1-gmail-api`), whether by its own host `gmail.googleapis.com` or by the shared one (`www.googleapis.com/gmail/`, `/upload/gmail/`, `/batch/gmail/`).

### Sign-in

"Logga in med Google" mirrors Microsoft sign-in (#7): authorization code flow with PKCE, an HMAC-signed single-use `state` bound to a browser cookie, a nonce, scopes `openid email profile` only, `access_type=online` (no refresh token), the ID token verified against Google's JWKS (`iss`, `aud`, `exp`, `nonce`) and `email_verified` required. The account is linked only to an existing user with that verified address or to a pending invitation to it; otherwise sign-in is refused ("Du har ingen inbjudan till Älgamo CRM"). If every such invitation is revoked, expires or is used between the lookup and the accept, the sign-in is refused the same way and no session is made. The CRM keeps no Google token. Sign-in scopes need no Google verification.

**`email_verified` counts only where Google is authoritative for the address** (`crm.auth.google.email_authoritative`): a Google Workspace account (the ID token carries `hd`), or an address Google issues itself (@gmail.com, @googlemail.com). A consumer Google account can be registered on any outside address, for example a member's Microsoft 365 address; Google then sets `email_verified` after one code sent to that mailbox at sign-up and never checks again. Trusting it would let anyone who once read one email at a member's address create a lasting Google login to that member's CRM account, past the mailbox's own MFA and conditional access and surviving any later password reset. This is the same reason the Microsoft path requires `xms_edov` (security review 2026-12-06), and it follows Google's guidance for `email`, `email_verified` and `hd`. Such an account is refused as `google_unverified_domain` ("Google kan inte intyga att adressen är din …"); the member signs in with Microsoft or a password instead. An identity that is already linked signs in by its `sub`, whatever its email claim says. `hd` is not required to equal the address's domain: a Workspace user's primary address may be on a secondary domain of the same Workspace, which that Workspace has also verified.

### Draft strategy

Option 3: **"Öppna i Gmail" opens the Gmail compose window by URL** (`crm.mail.google.compose`, `GmailComposeProvider`): recipients, subject and the plain-text body, every value percent-encoded as UTF-8. A link over 1,800 characters opens with recipients (To and Cc) and subject only, and the text is copied to the clipboard ("Texten är kopierad – klistra in den i mejlet"). If even that is too long, the Cc recipients, then the subject, then the last To recipients are left out of the link, and the member is shown exactly what to add by hand. The `view=cm` format is not formally documented by Google, so the builder is isolated and unit-tested (`tests/unit/test_gmail_compose_url.py`) and can be swapped alone. If Google ignores `authuser`, the member switches account in Gmail.

Because the CRM cannot see a compose window, the outreach item then asks **"Har du skickat mejlet?"**; "Ja, markera som skickat" records the send and starts the follow-up timer ([send-detection.md](../email/send-detection.md)). With a synced Gmail mailbox (#125) the dialog instead waits for the send to show up in Skickat.

Option 2 stays a possible optional, **default-off** "real draft" path, decided by the spike and by a verification path for the restricted `gmail.insert` scope, in a later ADR.

### Gmail metadata (#125)

"Anslut Gmail" asks for `gmail.metadata` alone, with its own OAuth flow (`/api/mail/google/callback`, `include_granted_scopes=false`, offline access), separate from sign-in. The scope reads headers and labels, never a body, and cannot send. Every token response at connect and refresh passes `assert_granted_google_scopes`; a grant with a forbidden scope is revoked at Google, nothing is stored, and the refusal is audited (`mail_account.connect_refused`). The Gmail client allows `GET` of `profile`, `messages`, `messages/<id>` and `history` only. The feature is off until `GMAIL_SYNC_ENABLED=true`, which the owner sets once `gmail.metadata` is on the consent screen and a verification path below is in place. Details in [gmail.md](../email/gmail.md).

### Spike: `users.messages.insert` with the `DRAFT` label

**Result: not yet run, to be done by the owner.** There is no Google test account in the development environment, so nothing is claimed here. Time box half a day, with a test Google account and fictional data only:

1. In a separate Google Cloud test project, create an OAuth client (type Desktop or Web, redirect `http://127.0.0.1:8765/`), consent screen in **Testing**, the test account as test user, scope `https://www.googleapis.com/auth/gmail.insert` only.
2. Get a token with that one scope (for example Google's OAuth 2.0 Playground with "Use your own OAuth credentials", or a short script with `google-auth-oauthlib`). Confirm the granted `scope` contains nothing else.
3. Build an RFC 822 message with fictional data (`From:` the test account, `To: anna.testsson@example.com`, `Subject: Spike – åäö`, a plain-text body with å, ä, ö and two paragraphs), base64url-encode it, and call `POST https://gmail.googleapis.com/gmail/v1/users/me/messages` with `{"raw": "...", "labelIds": ["DRAFT"]}`.
4. In Gmail on the web, then the Gmail mobile app: is the message in Utkast? Can it be opened in the compose window, edited (recipient, subject, body) and sent? Does the sent message thread correctly and keep å/ä/ö? Does Gmail treat it as a draft through `users.drafts.list` (needs a read scope; skip if not available)?
5. Revoke the token at <https://myaccount.google.com/permissions> and delete the test project.
6. Write the outcome here in text (no screenshots with real data): "works", "works with limits: …" or "does not work". If it works, record it as the optional default-off "real draft" path, noting that `gmail.insert` is restricted and needs a verification path below before it can be offered.

### Verification paths

| Path | Requirements | Consequences |
|:--|:--|:--|
| (a) App "In production" but unverified | Publishing status In production; fewer than 100 users, each clicking through Google's "unverified app" warning | Works for #125's `gmail.metadata` at small scale. An app left in **Testing** gets refresh tokens that expire after 7 days, which is not acceptable for a synced mailbox. The warning screen looks alarming; the 100-user cap counts every user ever |
| (b) Workspace admin marks the app as trusted | A Google Workspace admin of the member's organization trusts the OAuth client in the Admin console (API controls, third-party app access) | No warning and no verification for that Workspace's users. Covers only that Workspace, never consumer @gmail.com accounts. Where Älgamo's own Workspace owns the Cloud project, an **Internal** app is the same idea for Älgamo's users |
| (c) Full restricted-scope verification plus CASA | Brand and scope verification by Google, a CASA assessment by an authorized assessor, revalidated every year | Works for anyone. Costs money and time every year (get assessor quotes first) |

**Recommendation:** (b) where a Workspace admin exists, (a) otherwise. Revisit (c) only if external customers ever use the CRM. Sign-in alone (`openid email profile`) needs none of them.

### Consent-screen checklist (done by the owner in the Google Cloud console, not in code)

- [ ] App name "Älgamo CRM"; app logo only if brand verification is wanted.
- [ ] Authorized domain `algamo.se`.
- [ ] Homepage and privacy policy on algamo.se; the privacy policy names Google as a processor of mailbox data for members who use Google.
- [ ] Support email: a role address (not a person's own).
- [ ] Developer contact: a role address.
- [ ] Scopes on the consent screen: `openid`, `email`, `profile` only (add `gmail.metadata` only when #125 ships with a verification path).
- [ ] OAuth client (Web application) with redirect URIs `https://crm.algamo.se/api/auth/google/callback` (sign-in) and `https://crm.algamo.se/api/mail/google/callback` (Gmail connect, #125), plus staging's own client with staging's URLs.
- [ ] Publishing status **In production** (not Testing).
- [ ] `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` only in the server env file ([secrets.md](../secrets.md)), never in the repository.

## Consequences

- Google users sign in and open prepared emails in Gmail; nothing in the CRM can send through Gmail, by permission (no scope at all) as well as by code.
- Gmail drafts are plain text without attachments (a quote PDF is offered for download instead) and are invisible to the CRM: the member confirms the send, unless their Gmail mailbox is synced (#125), which detects sends and replies from metadata. Gmail sync stays switched off until a verification path is chosen.
- The Gmail compose URL is undocumented: if Google changes it, only `build_gmail_compose_url` changes.
- Revisit when the spike has run, when #125 picks a verification path, or if external customers ever use the CRM.
