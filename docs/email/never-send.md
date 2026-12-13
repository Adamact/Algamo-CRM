# The CRM never sends email (R1)

Älgamo CRM prepares email; a person sends it from their own mail client. That promise holds for every organization using the CRM and every feature, and it is enforced mechanically (#68) so that no change can break it by accident.

## Microsoft (Outlook)

- The app requests exactly `openid`, `email`, `offline_access`, `User.Read` and `Mail.ReadWrite` (`src/crm/mail/scopes.py`, `MICROSOFT_MAIL_SCOPES`). `Mail.ReadWrite` is enough to read mail and to create a draft (`POST /me/messages`).
- "Anslut kalender" (#127) adds only `Calendars.ReadBasic` (`MICROSOFT_CALENDAR_SCOPES`): read-only, no bodies. `Calendars.ReadWrite` and `Calendars.ReadWrite.Shared` are forbidden like the send scopes, so the CRM can never create a meeting or send an invitation ([calendar.md](calendar.md)).
- It never requests `Mail.Send` or `Mail.Send.Shared`, and never `/.default`, which grants whatever the app was ever consented to and so could include a send permission.
- A draft opens in Outlook on the web through the message's `webLink`; the person checks it and presses Send. Fallbacks are an `.eml` file with `X-Unsent: 1` (opens as an unsent message in desktop clients) and a `mailto:` link.
- The Entra app registration's configured permissions are checked by hand every milestone ([security/entra-app.md](../security/entra-app.md)).

## Gmail (later)

Every Gmail scope that can create drafts through the API can also send them: `gmail.compose`, `gmail.modify` and the full-access scope `https://mail.google.com/` all allow `drafts.send`. So the CRM requests none of them, and `gmail.send` neither. A Gmail draft opens as a prefilled Gmail compose window (a link, no scope needed). Syncing uses a read-only metadata scope.

## Everything else

Invitations, password reset links, notifications and reminders never send email either. They are links the user copies or opens in their own mail client (`mailto:`), in-app notices, or drafts the user sends. The CRM has no SMTP configuration and no transactional-email service. An IMAP mailbox (#126, [imap.md](imap.md)) only gets drafts appended to its Drafts folder and its headers read; its form asks for no SMTP server and the guardrail fails on an `SMTP(` client.

## How it is enforced

| Where | What |
|:--|:--|
| `src/crm/security/forbidden_scopes.py` | The single list of send-capable scopes and send calls, used by the scanner and at runtime. |
| `src/crm/mail/scopes.py` | `MICROSOFT_MAIL_SCOPES`; `build_scope_param()` refuses `/.default` and any scope containing "send". A unit test fails when a scope is added or removed. |
| `src/crm/mail/guards.py` | `assert_no_send_scope()` checks the scopes a provider actually granted. `assert_allowed_mail_request()` refuses any request with a `send` or `sendMail` path segment. `mail_http_client()` builds every provider HTTP client with that check as a request hook, so a send call raises before anything leaves the process. |
| `scripts/guardrails/r1_mail.py` (CI job `guardrails`) | Scans code and config (`src`, `frontend/src`, `scripts`, `tests`, `deploy`, `pyproject.toml`, `frontend/package.json`, `.env.example`) for `r1-scope-name`, `r1-send-endpoint`, `r1-smtp` (including an SMTP client made by its class, `SMTP(`, #126) and `r1-send-dependency`. Markdown is not scanned, so documents like this one can name what is forbidden. The i18n catalogs and the guard module may name scopes but are scanned for everything else. |
| `.github/CODEOWNERS`, PR template | The files above need the owner's review; every PR confirms it adds no capability to send email. |

A finding names file, line and rule. Do not work around it: if a feature seems to need sending, it needs a draft instead.
