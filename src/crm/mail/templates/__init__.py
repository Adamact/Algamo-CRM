"""Email templates (#72): variable registry, pure renderer and the org's templates.

from crm.mail.templates import TemplateValues, render_template, register_variable
"""

from crm.mail.templates import entity as entity  # registers the entity type
from crm.mail.templates.render import Rendered, UnknownVariable, render_template, text_to_html
from crm.mail.templates.variables import (
    TemplateValues,
    Variable,
    catalog,
    register_variable,
    suggest,
    unregister_variable,
)

__all__ = [
    "Rendered",
    "TemplateValues",
    "UnknownVariable",
    "Variable",
    "catalog",
    "register_variable",
    "render_template",
    "suggest",
    "text_to_html",
    "unregister_variable",
]
