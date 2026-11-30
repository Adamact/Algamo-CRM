# Älgamo CRM: admin consent for IT administrators

**På svenska:** Din organisations Microsoft 365 kräver att en IT-administratör godkänner appen "Älgamo CRM" innan medarbetare kan logga in med sitt Microsoft-konto. Den här sidan beskriver vad appen är, vilka behörigheter den begär och hur du godkänner den. Appen skickar aldrig e-post.

---

## What the app is

Älgamo CRM is a customer relationship management system run by Älgamo Software AB and hosted in the EU. Members of your organization who have been invited to the CRM sign in with their Microsoft work or school account. Signing in never creates an account: only people who already have a CRM account can get in.

- **Publisher:** Älgamo Software AB (publisher domain `algamo.se`)
- **App name:** Älgamo CRM

## Permissions requested for sign-in

Delegated permissions only (the app acts as the signed-in user, never on its own):

| Permission | What it allows |
|:--|:--|
| `openid` | Sign the user in. |
| `profile` | Read the user's name. |
| `email` | Read the user's email address, to match an existing CRM account. |
| `User.Read` | Read the signed-in user's basic profile. |

**The app never requests permission to send email** (`Mail.Send` or similar), and it never asks for `.default`. If a later feature lets users save email drafts in their own mailbox, that is a **separate consent step** with its own permissions (`Mail.ReadWrite`, `offline_access`), requested only when a user chooses to connect their mailbox. Even then, a person always presses Send in their own mail client.

## How to grant consent

Open this URL as a Global Administrator, Privileged Role Administrator or Cloud Application Administrator of your tenant, replacing `{tenant-id}` with your tenant id or domain:

```
https://login.microsoftonline.com/{tenant-id}/v2.0/adminconsent
  ?client_id={client-id}
  &scope=openid profile email User.Read
  &redirect_uri=https://crm.algamo.se/api/auth/microsoft/callback
```

Älgamo gives you `{client-id}` (the app's Application ID) together with this page. Review the permissions and choose **Accept**. Afterwards the app appears under **Enterprise applications** in your tenant, where you can also restrict it to selected users (Properties → Assignment required).

## Errors users may see

| Error | Meaning | What to do |
|:--|:--|:--|
| `AADSTS65001` | The user or an administrator has not consented to the app. | Grant admin consent as above. |
| `AADSTS90094` | Your tenant does not allow users to consent; an admin must approve. | Grant admin consent as above, or approve the user's admin consent request. |

In the CRM these show as "Din organisation kräver att en IT-administratör godkänner appen innan du kan logga in." with a link to this page.

## Contact

Questions about the app or this consent: contact Älgamo Software AB through your contact person at Älgamo.
