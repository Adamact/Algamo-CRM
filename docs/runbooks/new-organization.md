# Runbook: a new organization

Only the platform admin creates organizations (#28). The platform admin is a user whose id is in `PLATFORM_ADMIN_USER_IDS` in the server env file (`/etc/crm/crm.env`), never in the repo. Creating an organization gives the platform admin no access to its data. That only happens if they choose "Jag blir själv ägare".

Nothing is emailed by the CRM (R1). The first owner gets an invitation link that you share yourself.

Every name and address below is a placeholder. Never paste real ones into the repo, issues or commits (R2).

## Before anyone can sign in: the CLI

On the server, as the `crm` system user:

```sh
sudo -u crm /var/www/crm/app/deploy/crm-cli.sh crm org-create \
  --name "<Organisationens namn>" \
  --kind company \
  --template sales_b2b \
  --locale sv \
  --owner-email <first-owner@example.com>
```

- `--kind` is `company`, `association` or `other`.
- `--template` is `sales_b2b` (Försäljning, B2B), `sponsorship` (Sponsring, förening/partnerorganisation) or `empty`.
- `--slug <address>` sets the address. By default it is generated from the name, like `algamo-software-ab`.

The command prints the organization's id and slug and the owner's invitation link, valid for 14 days. The audit log records the creation as the system (`org.created`, `actor_type = system`).

## Afterwards: the admin page

Signed in as the platform admin, open **Organisationer** (`/admin/organizations`). You can also reach it from the organization switcher's "Administration", or from "Skapa din första organisation" on the page shown to a user without organizations. Users and invitations into existing organizations are on the **Användare** tab ([users.md](users.md)).

1. Fill in Namn. Adress follows the name until you edit it, and the form shows right away when it is upptagen or reserverad.
2. Choose Typ, Standardspråk and Mall.
3. Either enter **Första ägarens e-postadress**, or tick **Jag blir själv ägare** to become the owner yourself and open the organization directly.
4. "Skapa organisation" shows the owner's link once. Use "Kopiera länk", "Kopiera meddelande" (the full invitation text) or "Öppna i e-post", which opens a prepared message in your own mail client. You press Send.

The list below the form shows names, addresses, types, active member counts and creation dates, and never anything from inside the organizations.

## The DPA (#114)

Every new organization starts as `customer_controller`: Älgamo is its processor, and an owner or admin accepts the personuppgiftsbiträdesavtal under Inställningar → Integritet before the organization stores contacts ([docs/legal/README.md](../legal/README.md#när-en-ny-organisation-börjar)). The acceptance (version, who, when, stated role) is in the organization's history and in the audit log as `privacy.dpa_accepted`.

**Älgamo's own organization only**, once, after creating it: Älgamo Software AB is the controller there, so there is nothing to accept.

```sh
sudo -u crm /var/www/crm/app/deploy/crm-cli.sh crm org-set-gdpr-role <org_id> controller_self
```

The audit log records it as `org.gdpr_role_changed` (`actor_type = system`, with `--operator` or the OS account). Never put this in seed data.

## The first owner

- The invitation requires the invited address to match when it is accepted (#25). If the person has no usable Microsoft account, they choose a password account when accepting the link. A lost link is replaced by creating a new invitation: in the organization, Medlemmar → Väntande inbjudningar, or ask the new owner to do it.
- Once accepted, the owner invites the rest of the team from Inställningar → Medlemmar. The platform admin can also invite anyone into the organization from Administration → Användare, or with **Bjud in** in the organization list.

## If it goes wrong

- `slug_taken` / `slug_reserved`: choose another address.
- Creating the organization runs in one transaction. If a template hook fails, nothing is created and the error is in `journalctl --namespace=crm -u crm-api`.
