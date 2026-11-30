# Incident response

For a suspected security incident: a leaked secret, an account takeover, data visible to the wrong organization, a compromised server or dependency. Work through the steps in order and write down what you do as you go (time, action, result) in a copy of the [incident template](incident-template.md), **stored outside the public repo**.

The CRM sends nothing itself (R1): every notification below is written and sent by a person from their own mail client.

## 1. Contain (first hour)

| Situation | Action |
|:--|:--|
| A secret leaked (env file, token, key) | Rotate it now ([secrets.md](../secrets.md#inventory)): Fernet keys → re-encrypt tokens; `SESSION_SECRET` → all OAuth states and invite links become invalid; database or Redis passwords → `ALTER ROLE` / ACL, update the env file, restart. |
| An account is compromised | Deactivate the user (`crm-cli.sh crm user-deactivate --email …` signs out every session); revoke sessions (`crm user-revoke-sessions`, #107); for Microsoft accounts the user's tenant admin resets the account. |
| An attacker is active | Block the address at nginx (`deny <ip>;` in the CRM server block, reload); stop `crm-worker` if jobs are involved. |
| The server is compromised | Take the CRM offline (`systemctl stop crm-api crm-worker`), keep the disk for investigation, restore onto a new server from backup ([operations.md](../operations.md#disaster-recovery-onto-a-new-server)). |
| A malicious dependency | Pin the previous version, redeploy, then investigate what ran. |

## 2. Investigate

- **Audit log** (`audit_log`, #19): who did what, in which organization, from which IP hash.
- **Field history** (`record_events`, #18): which records changed, old → new.
- **Application logs:** `journalctl --namespace=crm -u crm-api -u crm-worker --since "…"` (JSON lines; find a request by its `request_id`).
- **nginx:** `/var/log/crm-nginx/crm.access.log` and `crm.error.log` (no query strings).
- **Scope:** which organizations, which data, since when. Assess whether a server-level incident also affects the co-hosted app, and the reverse.

## 3. Breach assessment (GDPR)

Decide within **72 hours of becoming aware** whether it is a personal data breach and who must be told. Record the assessment even if the answer is "no notification".

| Whose data | Älgamo's role | What to do |
|:--|:--|:--|
| Älgamo Software AB's own organization | **Controller** | Notify IMY within 72 hours of becoming aware (art. 33), unless the breach is unlikely to result in a risk to people's rights and freedoms. If the risk is high, inform the people affected without undue delay (art. 34). |
| Another organization using the CRM | **Processor** | Notify that organization (the controller) without undue delay; the DPA target is **24 hours**. The controller decides on notifying IMY and the people affected; help them with the facts. |

IMY guidance: <https://www.imy.se/verksamhet/dataskydd/det-har-galler-enligt-gdpr/personuppgiftsincidenter/>.

## 4. Record and follow up

- Complete the incident record (template) and add the breach to the **art. 33(5) breach register**. Both live in private EU storage, **never in this repository**: the repo holds only the empty template.
- File follow-up issues for the fixes without details that would help an attacker until they are fixed; private details stay in the incident record.
- Update the [threat model](../security/threat-model.md) if the incident showed a missing threat or mitigation.
