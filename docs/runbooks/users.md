# Runbook: users

The CRM never sends email (R1). Every way in is a link that an admin shares: an invitation link (14 days) or a password reset link (60 minutes, single use). There is no self-signup.

Every name and address below is a placeholder. Never paste real ones into the repo, issues or commits (R2).

## Becoming platform admin

The platform admin is identified by user id in `PLATFORM_ADMIN_USER_IDS` in the server env file (`/etc/crm/crm.env`), never by email. To find your id, sign up through an invitation first (or `crm user-create`), then:

```sh
sudo -u crm /var/www/crm/app/deploy/crm-cli.sh crm user-show --email <you@example.com>
```

Add the printed id to `PLATFORM_ADMIN_USER_IDS` (comma-separated for several) and restart `crm-api`. Locally, put it in `.env` and restart `crm serve`.

## Platform admin: Administration → Användare

Open it from the organization switcher's **Administration**, or `/admin/users`. Being platform admin still gives no access to any organization's records (only an owner's time-boxed support grant does, [support-access.md](../security/support-access.md)): the page shows names, addresses, organizations, roles, sign-in methods and account status only.

- **Ny användare**: an address, an organization and a role (Ägare included) give an invitation link. A new person creates their account when they open it. Someone who already has an account signs in and joins.
- **Lägg till i organisation** (row menu): the same, for an existing account.
- **Länk för nytt lösenord** (row menu): a single-use link, valid for 60 minutes. Using it signs the person out everywhere.
- **Inaktivera konto / Återaktivera konto**: deactivating signs the person out everywhere and blocks sign-in in every organization. Nothing is deleted. You cannot deactivate yourself.
- **Organisationer** has a **Bjud in** button per organization, with the same dialog.

Each link is shown once: use "Kopiera länk" or "Öppna i e-post" (a prepared message in your own mail client). Invitations are recorded as `member.invited` in the organization's audit log with you as actor. Reset links and account (de)activation are recorded as platform-level audit rows.

## Org admins: Inställningar → Medlemmar

- **Bjud in medlem**: email, role and an optional message give an invitation link. Only owners can invite owners.
- **Länk för nytt lösenord** (row menu): only offered for an active member whose account belongs to this organization alone, and never for yourself. Administratörer cannot reset Ägare. A person in several organizations needs the platform admin, otherwise one organization's admin could take over an account that also opens another. The platform admin's own account is never resettable from an organization. Nor is a member whose Outlook is connected here or whose synced mail is here: signed in as them, the admin would read every message in full, whatever share level they chose ("Personens e-post är kopplad här"); the platform admin makes that link. A link dies when its user joins another organization or resets the password with another link.

## Command line

On the server, prefix with `sudo -u crm /var/www/crm/app/deploy/crm-cli.sh`.

| Command | What it does |
| --- | --- |
| `crm user-create --email … --name …` | Creates a password account (asks for the password). `--microsoft-only` creates one without a password. |
| `crm user-show --email …` | Prints the id and whether the account is platform admin. |
| `crm user-reset-link --email …` | Prints a reset link (60 minutes, single use). |
| `crm user-set-password --email …` | Sets a password and signs the user out everywhere. |
| `crm user-deactivate --email …` | Deactivates the account and signs it out everywhere. |
| `crm org-create …` | Creates an organization with an owner invitation ([new-organization.md](new-organization.md)). |
