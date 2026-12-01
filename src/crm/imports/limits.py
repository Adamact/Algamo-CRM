"""Import limits (#54). Each refusal is an error code the frontend translates (R5)."""

from datetime import timedelta

MAX_SOURCES_PER_BATCH = 10  # import_too_many_sources: "Max 10 filer per import."
MAX_ROWS_PER_SOURCE = 10_000  # import_source_too_many_rows
MAX_ROWS_PER_BATCH = 20_000  # import_batch_too_many_rows
# One staging request: keeps every request under nginx's default 1 MB body limit.
MAX_ROWS_PER_REQUEST = 500  # import_chunk_too_large
MAX_REQUEST_BYTES = 900 * 1024  # import_chunk_too_large
MAX_ROWS_PER_PAGE = 500

# The personnummer column guard: this share of a column's non-empty values.
PERSONAL_ID_SHARE = 0.2

# Retention (crm.imports.retention).
DRAFT_RETENTION = timedelta(days=7)
UNDO_WINDOW = timedelta(days=30)
