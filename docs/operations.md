# Operations

Recurring operational tasks and dates to keep track of. Deployment itself is in [architecture.md](architecture.md); secrets and rotation in [secrets.md](secrets.md).

## Expiring credentials

| Credential | Where the value lives | Expires | Renew |
|:--|:--|:--|:--|
| Microsoft client secret (`MICROSOFT_CLIENT_SECRET`) | `/etc/crm/crm.env`, local `.env` | _fill in when created (max 24 months)_ | see below |

### Microsoft client secret

The Entra app registration's client secret (see [entra-app-registration.md](entra-app-registration.md#client-secret)) lives at most 24 months. When it expires, Sign in with Microsoft stops working (the token exchange fails and users see the generic error); password login is unaffected.

1. At least two weeks before expiry: **Certificates & secrets → New client secret** in the app registration.
2. Put the new value in `/etc/crm/crm.env` (and your local `.env`), restart the API.
3. Sign in with Microsoft once to check, then delete the old secret in the portal.
4. Update the expiry date in the table above.
