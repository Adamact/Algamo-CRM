"""The suggested Attestro plan for a lead's invoice volume (#48).

    suggest_attestro_tier(250, ATTESTRO_TIERS)  # "tier_300"

Plans are tiered by supplier invoices per month; above the last tier is Enterprise. The
thresholds live once, in the `attestro` field template (crm.kunder.field_templates.
attestro), and reach the frontend as a hint on `estimated_tier`; the TypeScript mirror is
frontend/src/lib/attestroTier.ts and both are tested with
tests/fixtures/attestro_tier_cases.json. Prices are not stored here.
"""

from collections.abc import Sequence

# (upper bound in invoices per month, option value), ascending.
Tiers = Sequence[tuple[int, str]]
ENTERPRISE = "enterprise"


def suggest_attestro_tier(invoices_per_month: float | None, tiers: Tiers) -> str | None:
    """The first tier whose bound covers the volume; Enterprise above them; None for no
    volume, zero or a negative number."""
    if invoices_per_month is None or invoices_per_month <= 0:
        return None
    for bound, value in tiers:
        if invoices_per_month <= bound:
            return value
    return ENTERPRISE
