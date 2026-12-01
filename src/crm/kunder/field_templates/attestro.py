"""Field template `attestro` (#48): Älgamo's Attestro profile on companies.

Attestro checks supplier invoices from Fortnox or Spiris. To qualify a lead: roughly how
many supplier invoices it handles per month, which accounting system it uses and which
plan it would likely land on. These fields belong to the organization that applies the
template only (`crm apply-field-template --org <slug> --template attestro`); the slug is
never committed (R2).
"""

from crm.kunder.field_templates import FieldTemplate, TemplateField, register_field_template

# Supplier invoices per month -> plan; above the last one is Enterprise. Defined only here.
ATTESTRO_TIERS: tuple[tuple[int, str], ...] = (
    (100, "tier_100"),
    (300, "tier_300"),
    (750, "tier_750"),
    (1500, "tier_1500"),
)

ATTESTRO = FieldTemplate(
    "company",
    (
        TemplateField(
            "invoices_per_month",
            "Fakturor/mån",
            "number",
            help_text="Uppskattat antal leverantörsfakturor per månad",
        ),
        TemplateField(
            "accounting_system",
            "Bokföringssystem",
            "select",
            options=(("fortnox", "Fortnox"), ("spiris", "Spiris"), ("other", "Annat")),
        ),
        TemplateField(
            "accounting_system_other",
            "Annat bokföringssystem",
            "text",
            visible_when={"field_key": "accounting_system", "equals": "other"},
        ),
        TemplateField(
            "estimated_tier",
            "Uppskattad nivå",
            "select",
            options=(
                ("tier_100", "100 fakturor/mån"),
                ("tier_300", "300 fakturor/mån"),
                ("tier_750", "750 fakturor/mån"),
                ("tier_1500", "1 500 fakturor/mån"),
                ("enterprise", "Enterprise (över 1 500)"),
            ),
        ),
    ),
    hints={
        # The suggestion chip next to Uppskattad nivå: the volume field and the tiers.
        "estimated_tier": {
            "kind": "attestro_tier",
            "source_field": "cf_invoices_per_month",
            "tiers": [{"max": bound, "value": value} for bound, value in ATTESTRO_TIERS],
            "above": "enterprise",
        }
    },
)

register_field_template("attestro", ATTESTRO)
