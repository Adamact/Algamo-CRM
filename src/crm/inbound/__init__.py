"""Inkommande formulär (#123): signed form submissions from a website become leads.

- `signature`: the `X-Algamo-Signature` header (HMAC-SHA256, 5-minute window).
- `payload`: the submission's JSON model.
- `endpoints`: the settings rows and their encrypted secrets.
- `submissions`: the delivery log.
- `intake`: the job's processing into Företag, Kontaktperson, Affär, note and follow-up.
- `retention`: the 90-day payload purge and the GDPR erasure hook.

See docs/integrations/inbound-forms.md.
"""
