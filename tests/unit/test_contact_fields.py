"""Normalizing phone, domain, URL and postal code (#34). Numbers are from PTS's series
for fiction (crm.fictional.phones)."""

import pytest

from crm.domain.contact_fields import (
    FieldInvalid,
    normalize_domain,
    normalize_phone,
    normalize_postal_code,
    normalize_url,
    phone_display,
)


@pytest.mark.parametrize(
    ("raw", "e164"),
    [
        ("08-4650 04 17", "+46846500417"),
        ("070-174 06 42", "+46701740642"),
        ("+46 70 174 06 42", "+46701740642"),
        ("0046701740642", "+46701740642"),
        ("", None),
        (None, None),
    ],
)
def test_phone_becomes_e164(raw: str | None, e164: str | None) -> None:
    assert normalize_phone(raw) == e164


@pytest.mark.parametrize("raw", ["inte ett nummer", "12", "+46 1"])
def test_bad_phone_numbers_are_refused(raw: str) -> None:
    with pytest.raises(FieldInvalid) as caught:
        normalize_phone(raw)
    assert caught.value.reason == "phone"


def test_phone_display_is_national_for_swedish_numbers() -> None:
    assert phone_display("+46846500417") == "08-465 004 17"
    assert phone_display("+4520123456").startswith("+45")
    assert phone_display(None) is None
    assert phone_display("trasig") == "trasig"


@pytest.mark.parametrize(
    ("raw", "domain"),
    [
        ("https://www.Exempel.test/om-oss?x=1", "exempel.test"),
        ("exempel.test", "exempel.test"),
        ("WWW.EXEMPEL.TEST", "exempel.test"),
        ("http://xn--keri-poa.test", "åkeri.test"),
        ("åkeri.test", "åkeri.test"),
        (" ", None),
    ],
)
def test_domains_are_normalized(raw: str, domain: str | None) -> None:
    assert normalize_domain(raw) == domain


@pytest.mark.parametrize("raw", ["localhost", "inte en domän", "exempel..test", "http://[::1"])
def test_bad_domains_are_refused(raw: str) -> None:
    with pytest.raises(FieldInvalid):
        normalize_domain(raw)


def test_urls_get_a_scheme_and_must_be_web_addresses() -> None:
    assert normalize_url("exempel.test/om") == "https://exempel.test/om"
    assert normalize_url("http://exempel.test") == "http://exempel.test"
    assert normalize_url("") is None
    for bad in (
        "ftp://exempel.test",
        "https://",
        "exempel test.se",
        "https://localhost",
        "https://[exempel.test",  # urlsplit raises on an unclosed bracket
        "http://[::1",
        "exempel.test]",
    ):
        with pytest.raises(FieldInvalid) as caught:
            normalize_url(bad, "website_url")
        assert caught.value.reason == "website_url"


def test_postal_codes() -> None:
    assert normalize_postal_code("11122") == "111 22"
    assert normalize_postal_code("SE-111 22") == "111 22"
    assert normalize_postal_code(" 111  22 ") == "111 22"
    assert normalize_postal_code("", "SE") is None
    assert normalize_postal_code("1050", "DK") == "1050"
    for bad, country in (("1112", "SE"), ("ABCDE", "SE"), ("12345678901", "GB")):
        with pytest.raises(FieldInvalid):
            normalize_postal_code(bad, country)
