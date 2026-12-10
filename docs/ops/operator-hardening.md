# Operator hardening checklist

The CRM is only as safe as the accounts that can reach it. Tick each item with the date it was done or verified, and re-check at every milestone. Host-wide settings are shared with the co-hosted app: verify them, and change them only after checking the effect on it.

## Accounts

| Item | Done |
|:--|:--|
| GitHub: passkey or security-key MFA; recovery codes stored offline | |
| Hetzner account (Robot and Cloud console): passkey or security-key MFA | |
| Entra admin account: passkey or security-key MFA | |
| Älgamo's Microsoft 365: MFA for every account that can reach the CRM or its mail | |
| DNS registrar for `algamo.se`: MFA and registrar lock | |
| Storage Box (backups): strong unique password, sub-account per use, SSH keys only | |
| Uptime monitor (#105): MFA | |
| Recovery codes for all of the above stored offline, with the operator's offline copy of the secrets ([secrets.md](../secrets.md#inventory)) | |
| Entra admin role on a separate account from the daily account, if feasible | |
| No classic GitHub personal access tokens; only fine-grained tokens with an expiry | |

## Server

| Item | Done |
|:--|:--|
| SSH: key-only login (ed25519), `PasswordAuthentication no` | |
| Root login disabled, or key-only (`PermitRootLogin prohibit-password`) | |
| Unattended security upgrades enabled | |
| Only ports 22, 80 and 443 open to the internet; Postgres and Redis on localhost only | |

## Break-glass

If the operator is unavailable, the contact person of each organization using the CRM should know:

- whom to contact at Älgamo Software AB, and how;
- what to expect: the CRM keeps running unattended and backups continue, but no one can change access, restore or deploy until the operator is back (an accepted risk in the [threat model](../security/threat-model.md#accepted-risks));
- where their own data can be exported from in the meantime (Inställningar, once exports exist).

| Item | Done |
|:--|:--|
| Break-glass note shared with each organization's contact person | |
