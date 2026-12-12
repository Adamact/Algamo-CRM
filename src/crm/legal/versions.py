"""Versions of the legal documents in docs/legal/ (#113, #114).

The documents' front matter is the source; these constants are what the server checks an
acceptance against. tests/unit/test_legal_versions_match_docs.py fails when they diverge,
so bumping a document means bumping it here in the same PR. The frontend reads the same
front matter at build time, so the version it shows is the version it sends.

- DPA_VERSION: `personuppgiftsbitradesavtal.md`. An organization that accepted an older
  version sees "Ny version att godkänna".
- SUBPROCESSORS_VERSION / SUBPROCESSORS_CHANGED_AT: `underbitraden.md`. Org admins see a
  change banner for 30 days after the change date.
"""

from datetime import date

DPA_VERSION = "1.0"
SUBPROCESSORS_VERSION = "1.0"
SUBPROCESSORS_CHANGED_AT = date(2026, 12, 10)
