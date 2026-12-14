# The CRM never sends email (R1)

Älgamo CRM prepares email; a person sends it from their own mail client. That promise holds for every organization using the CRM and every feature, and it is enforced mechanically (#68) so that no change can break it by accident.

## Microsoft (Outlook)

- The app requests exactly `openid`, `email`, `offline_access`, `User.Read` and `Mail.ReadWrite` (`src/crm/mail/scopes.py`, `MICROSOFT_MAIL_SCOPES`). `Mail.ReadWrite` is enough to read mail and to create a draft (`POST /me/messages`).
- "Anslut kalender" (#127) adds only `Calendars.ReadBasic` (`MICROSOFT_CALENDAR_SCOPES`): read-only, no bodies. `Calendars.ReadWrite` and `Calendars.ReadWrite.Shared` are forbidden like the send scopes, so the CRM can never create a meeting or send an invitation ([calendar.md](calendar.md)).
- It never requests `Mail.Send` or `Mail.Send.Shared`, and never `/.default`, which grants whatever the app was ever consented to and so could include a send permission.
- A draft opens in Outlook on the web through the message's `webLink`; the person checks it and presses Send. Fallbacks are an `.eml` file with `X-Unsent: 1` (opens as an unsent message in desktop clients) and a `mailto:` link.
- The Entra app registration's configured permissions are checked by hand every milestone ([security/entra-app.md](../security/entra-app.md)).

## Google and Gmail

Every Gmail scope that can create drafts through the API can also send them: `gmail.compose`, `gmail.modify` and the full-access scope `https://mail.google.com/` all allow `drafts.send`. So the CRM requests none of them, and `gmail.send` neither ([ADR 0004](../adr/0004-gmail-scopes.md)).

- "Logga in med Google" (#124) asks for `openid email profile` only and keeps no Google token. `src/crm/mail/google/scopes.py` holds the allowed and forbidden Google scopes; `assert_granted_google_scopes()` checks every Google token response.
- A Gmail draft opens as a prefilled Gmail compose window ("Öppna i Gmail", `src/crm/mail/google/compose.py`): a link, no scope needed. The person presses Send in Gmail.
- Syncing (#125, [gmail.md](gmail.md)) uses the read-only `gmail.metadata` scope alone; a grant with any other Gmail scope is revoked and not stored. Only `src/crm/mail/google/` may call the Gmail API host, and its client allows `GET` of the profile, message metadata and history only.

## Newsletter (Brevo)

The newsletter is written and sent by a person in the organization's own Brevo account, never by the CRM ([ADR 0003](../adr/0003-newsletter-esp.md)). The CRM only keeps the account's lists up to date, takes opt-outs back and registers signups. Two barriers:

- **Brevo:** the CRM's API key is created *Restricted*, with Email campaigns, Transactional email, SMS and WhatsApp set to None, so Brevo itself refuses a send.
- **The CRM:** `src/crm/esp/` reaches Brevo only through an endpoint allowlist (`crm.esp.allowlist`). Every request is checked in the HTTP transport, and anything not on the list raises `EspForbiddenEndpoint` before it leaves the process. No campaign, transactional (`/smtp/`), SMS, WhatsApp, invitation or event endpoint is on it.

The one allowlisted call that makes Brevo send anything is the double-opt-in confirmation (`POST /v3/contacts/doubleOptinConfirmation`, #143): the email a person asked for by signing up, never marketing. It is never retried after a server error, so nobody gets two.

## Everything else

Invitations, password reset links, notifications and reminders never send email either. They are links the user copies or opens in their own mail client (`mailto:`), in-app notices, or drafts the user sends. The CRM has no SMTP configuration and no transactional-email service. An IMAP mailbox (#126, [imap.md](imap.md)) only gets drafts appended to its Drafts folder and its headers read; its form asks for no SMTP server and the guardrail fails on an `SMTP(` client.

## How it is enforced

| Where | What |
|:--|:--|
| `src/crm/security/forbidden_scopes.py` | The single list of send-capable scopes, mail send calls and ESP send endpoints, used by the scanner and at runtime. |
| `src/crm/mail/scopes.py` | `MICROSOFT_MAIL_SCOPES`; `build_scope_param()` refuses `/.default` and any scope containing "send". A unit test fails when a scope is added or removed. |
| `src/crm/mail/guards.py` | `assert_no_send_scope()` checks the scopes a provider actually granted. `assert_allowed_mail_request()` refuses any request with a `send` or `sendMail` path segment. `mail_http_client()` builds every provider HTTP client with that check as a request hook, so a send call raises before anything leaves the process. |
| `src/crm/mail/google/scopes.py` | `ALLOWED_GOOGLE_SCOPES`, `FORBIDDEN_GOOGLE_SCOPES` (the Gmail entries of the R1 list plus the restricted scopes no ADR approved) and `assert_granted_google_scopes()` for Google token responses (#124). |
| `src/crm/esp/allowlist.py` | The (method, path) allowlist per ESP provider and the transport that enforces it. `tests/unit/test_no_esp_send.py` fails if an entry could send, schedule or trigger email, and proves that a send request through the client never reaches the network. |
| `scripts/guardrails/r1_mail.py` (CI job `guardrails`) | Scans code and config (`src`, `frontend/src`, `scripts`, `tests`, `deploy`, `pyproject.toml`, `frontend/package.json`, `.env.example`) for `r1-scope-name`, `r1-send-endpoint`, `r1-gmail-api` (the Gmail API host under `src/` outside `src/crm/mail/google/`), `r1-esp-send-endpoint` (Brevo and MailerLite campaign, transactional, SMS, WhatsApp, automation and batch paths), `r1-smtp` (including an SMTP client made by its class, `SMTP(`, #126) and `r1-send-dependency`. Markdown is not scanned, so documents like this one can name what is forbidden. The i18n catalogs and the guard module may name scopes but are scanned for everything else. |
| `.github/CODEOWNERS`, PR template | The files above need the owner's review; every PR confirms it adds no capability to send email. |

A finding names file, line and rule. Do not work around it: if a feature seems to need sending, it needs a draft instead.
