"""Imports (#54 onwards): batches, sources (file > sheet) and staged rows.

The browser parses files (#55) and sends only mapped cells in chunks; the server
normalizes and validates them (crm.imports.staging) and keeps them in the staging tables
(`import_batches`, `import_sources`, `import_rows`, migration 0032) until commit (#60).

Decisions:
- Staging tables are transient working data: org-scoped with forced RLS (R3), but not
  history-tracked and without soft delete. The business records a commit creates or
  changes get full field history (#60). Batches are never hard-deleted (the durable
  record of an import); sources and rows are deleted explicitly and audited.
- File bytes are never stored: file name, size, SHA-256 and the mapped, normalized
  values only. Cell values are never logged or echoed in errors.
- Retention (crm.imports.retention): drafts expire after 7 days, committed data is purged
  30 days after the commit, and the GDPR erasure hook clears an erased record's rows.
- Every endpoint needs the `import` permission ("Får importera").
"""
