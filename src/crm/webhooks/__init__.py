"""Outgoing webhooks (#137): signed record events to URLs an organization admin chose.

- `outbox`: events written in the same transaction as the change (crm.tenant.tx).
- `endpoints`: the admin's subscriptions, their secrets and the delivery log.
- `dispatcher`: the worker job that signs, posts and retries; auto-disables after 20
  consecutive failures.
- `ssrf`: URL and address checks, at save time and at every delivery.
- `signing`: the X-Algamo-Signature scheme (shared with the inbound forms, #123).
- `retention`: payloads cleared after 30 days and on GDPR erasure.

See docs/integrations/webhooks.md.
"""
