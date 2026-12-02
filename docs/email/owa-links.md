# Opening an Outlook draft from the CRM

How the compose dialog (#75) opens a draft that the CRM created in a member's mailbox
(#74, [drafts.md](drafts.md)), and what is known about the links Outlook on the web
accepts.

## What the CRM does today

1. The member clicks **Skapa utkast i Outlook**. In the click handler itself, before any
   network call, the browser opens a blank tab (`window.open('about:blank', '_blank')`).
   Browsers block `window.open` after an `await`, so the tab has to exist first.
2. The API creates the draft and answers with a link.
3. The tab's `opener` is cut and the tab navigates to the link. Only `https:` links are
   ever opened.
4. If the browser blocked the tab, the dialog shows the link **Öppna utkastet i Outlook**
   instead. Afterwards **Öppna igen** opens the same link again.

`webLink` cannot be loaded in an iframe; the draft always opens in a tab of its own.

## The two links

| Link | Source | Behaviour |
|:--|:--|:--|
| `webLink` (default) | Returned by Graph with the draft; documented and stable | Opens the message in Outlook on the web. It may open in read mode, where the member clicks **Redigera** before sending |
| Compose deeplink (behind a flag) | Community-reported, not documented by Microsoft: `https://outlook.office.com/mail/deeplink/compose/{id}?ItemID={id}&exvsurl=1`, and the same path on `outlook.live.com` for personal accounts | Reported to open the draft directly in edit mode |

The deeplink is built by `compose_deeplink()` in `src/crm/mail/graph/provider.py` and is
only returned when `MAIL_OWA_COMPOSE_DEEPLINK=true`. The host follows the draft's
`webLink`: `outlook.live.com` for personal accounts, `outlook.office.com` otherwise.

The older new-message deeplink (`…/mail/deeplink/compose?to=…`) is not used at all: it
broke in 2023 and creates a draft the CRM cannot track.

## Spike status: not run yet

The half-day spike from #75 needs real mailboxes and was **not run** when the dialog was
built. Until someone has done it, the flag stays off and the CRM uses `webLink`.

To run it, with `MAIL_OWA_COMPOSE_DEEPLINK=false` and then `true` on a development or
staging instance, create a draft from the compose dialog and note for each account type:

| Account | `webLink` opens in | Deeplink opens in |
|:--|:--|:--|
| Microsoft 365 work or school account | _to be filled in_ | _to be filled in_ |
| Personal account (outlook.com / hotmail.com) | _to be filled in_ | _to be filled in_ |
| A mailbox hosted in another region than the member | _to be filled in_ | _to be filled in_ |

Also check that the draft still shows the CRM's subject, recipients and text with å, ä
and ö intact, and that the link works in a browser where the member is signed in to
another Microsoft account. Write the results into the table, and turn the flag on in
`docs/secrets.md` and on the server only if the deeplink opens the draft in edit mode for
both account types.

## Fallbacks

Members without a connected mailbox, or with desktop Outlook, use **Andra sätt att öppna**:
an `.eml` file (classic Outlook opens it as an editable draft; new Outlook may open it
read-only), a `mailto:` link, or copied text. All three are described in
[drafts.md](drafts.md).
