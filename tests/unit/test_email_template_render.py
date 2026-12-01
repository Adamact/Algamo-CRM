"""The email template renderer and variable registry (#72): Swedish characters, missing
values with and without a fallback, literal braces, whitespace inside braces, HTML
escaping, unknown variables with a suggestion, and variables other epics register."""

import pytest

from crm.core.errors import ApiError
from crm.mail.templates import (
    TemplateValues,
    catalog,
    register_variable,
    render_template,
    suggest,
    text_to_html,
    unregister_variable,
)
from crm.mail.templates.repo import clean
from crm.mail.templates.variables import DASH
from crm.seed.seeders.email_templates import TEMPLATES

VALUES = TemplateValues(
    contact={"first_name": "Åsa", "last_name": "Öberg", "job_title": "Ekonomichef"},
    company={"name": "Ängsbacka Bygg AB"},
    deal={"name": "Attestro 2027"},
    sender={"name": "Björn Sjöström"},
    organization={"name": "Demo Programvara AB"},
)


def test_values_and_text_with_swedish_characters() -> None:
    rendered = render_template(
        "Hej {kontakt.fornamn} på {foretag.namn}",
        "Hälsningar från {avsandare.fornamn} på {organisation.namn}, gäller {affar.namn}.",
        VALUES,
    )
    assert rendered.subject == "Hej Åsa på Ängsbacka Bygg AB"
    assert rendered.body_text == (
        "Hälsningar från Björn på Demo Programvara AB, gäller Attestro 2027."
    )
    assert rendered.missing == () and rendered.unknown == ()


def test_full_name_and_title() -> None:
    rendered = render_template("", "{kontakt.namn}, {kontakt.titel}", VALUES)
    assert rendered.body_text == "Åsa Öberg, Ekonomichef"


def test_missing_values_with_and_without_a_fallback() -> None:
    empty = TemplateValues()
    rendered = render_template("Hej {kontakt.fornamn|där}", "Hej {kontakt.fornamn}!", empty)
    assert rendered.subject == "Hej där"
    assert rendered.body_text == "Hej !"
    assert rendered.missing == ("kontakt.fornamn",)


def test_literal_braces_and_whitespace_inside_braces() -> None:
    rendered = render_template("", "{{kontakt.fornamn}} = { kontakt.fornamn | där }", VALUES)
    assert rendered.body_text == "{kontakt.fornamn} = Åsa"


def test_values_are_never_interpreted_as_template_syntax() -> None:
    values = TemplateValues(company={"name": "{kontakt.fornamn} AB"}, contact={"first_name": "X"})
    assert render_template("", "{foretag.namn}", values).body_text == "{kontakt.fornamn} AB"


def test_html_escapes_values_and_text() -> None:
    values = TemplateValues(company={"name": "<script>alert(1)</script> AB"})
    rendered = render_template("", "<b>Hej</b> {foretag.namn}", values)
    assert "<script>" not in rendered.body_html and "<b>" not in rendered.body_html
    assert "&lt;script&gt;alert(1)&lt;/script&gt; AB" in rendered.body_html
    assert rendered.body_text == "<b>Hej</b> <script>alert(1)</script> AB"


def test_paragraphs_line_breaks_and_links() -> None:
    html = text_to_html("Hej,\nrad två\n\nLäs https://exempel.example/demo?a=1&b=2.\n")
    assert html == (
        "<p>Hej,<br>rad två</p>"
        '<p>Läs <a href="https://exempel.example/demo?a=1&amp;b=2">'
        "https://exempel.example/demo?a=1&amp;b=2</a>.</p>"
    )
    assert "<a" not in text_to_html("http://inte-https.example")


def test_the_subject_is_one_line() -> None:
    values = TemplateValues(company={"name": "Rad 1\nRad 2"})
    assert render_template("Om\n{foretag.namn}", "", values).subject == "Om Rad 1 Rad 2"


def test_unknown_variables_get_a_suggestion() -> None:
    rendered = render_template("{kontakt.fornman}", "Hej {foretag.nam|er}", VALUES)
    assert [(u.key, u.suggestion, u.part) for u in rendered.unknown] == [
        ("kontakt.fornman", "kontakt.fornamn", "subject"),
        ("foretag.nam", "foretag.namn", "body"),
    ]
    assert rendered.unknown[1].position == 4
    assert suggest("helt.annat.okant") is None


def test_saving_rejects_an_unknown_variable() -> None:
    with pytest.raises(ApiError) as raised:
        clean({"name": "Test", "purpose": "other", "subject": "Hej", "body": "{kontakt.fornman}"})
    assert (raised.value.status, raised.value.code) == (422, "unknown_variable")
    assert raised.value.details["key"] == "kontakt.fornman"
    assert raised.value.details["suggestion"] == "kontakt.fornamn"


def test_register_variable_adds_to_the_catalog_and_renders() -> None:
    register_variable(
        "test.senaste_kontakt",
        "Test, senaste kontakt",
        "Test, last contact",
        lambda v: v.extra.get("last"),
    )
    try:
        assert "test.senaste_kontakt" in [entry["key"] for entry in catalog()]
        values = TemplateValues(extra={"last": "2026-11-30"})
        assert render_template("", "{test.senaste_kontakt}", values).body_text == "2026-11-30"
        with pytest.raises(ValueError, match="already registered"):
            register_variable("test.senaste_kontakt", "x", "x", lambda v: None)
    finally:
        unregister_variable("test.senaste_kontakt")
    with pytest.raises(ValueError, match="dotted lower-case"):
        register_variable("Kontakt Namn", "x", "x", lambda v: None)


def test_the_catalog_has_the_built_in_keys_with_labels() -> None:
    entries = {entry["key"]: entry for entry in catalog()}
    assert {
        "kontakt.fornamn",
        "kontakt.efternamn",
        "kontakt.namn",
        "kontakt.titel",
        "foretag.namn",
        "affar.namn",
        "avsandare.fornamn",
        "avsandare.namn",
        "organisation.namn",
    } <= entries.keys()
    assert entries["kontakt.fornamn"]["label_sv"] == f"Kontakt {DASH} förnamn"


def test_the_seed_templates_use_known_variables_and_no_addresses() -> None:
    for _org, _key, name, _purpose, _lang, _default, subject, body in TEMPLATES:
        rendered = render_template(subject, body, VALUES)
        assert rendered.unknown == (), name
        assert "@" not in subject + body
