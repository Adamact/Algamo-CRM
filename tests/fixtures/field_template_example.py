"""A fictional field template (#47) for the tests: not shipped, names no real organization."""

from crm.kunder.field_templates import FieldTemplate, TemplateField, register_field_template

EXAMPLE = FieldTemplate(
    "company",
    (
        TemplateField("alumn_i_foretaget", "Alumn i företaget", "boolean"),
        TemplateField("sponsorar", "Tidigare sponsorår", "number", help_text="Antal år"),
        TemplateField("niva", "Nivå", "select", options=("Bas", "Plus")),
    ),
)


def register() -> None:
    register_field_template("example", EXAMPLE)
