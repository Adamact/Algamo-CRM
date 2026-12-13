"""Newsletter signups (#143) without a database: the documented signing example, the
payload rules and the endpoint settings' validation. Fictional data (R2)."""

import pytest
from pydantic import ValidationError

from crm.core.errors import ApiError
from crm.inbound import signature
from crm.newsletter.signup import SignupPayload, address_of
from crm.newsletter.signup_endpoints import _redirect, _template, consent_text_for

BODY = (
    b'{"submission_id":"nl-1","email":"anna@example.com","consent_given":true,'
    b'"consent_text_version":1}'
)


def test_the_documented_signature_example_holds() -> None:
    # docs/integrations/newsletter-signup.md
    expected = "c64848e8f4ed5a594b4b1e383ca7da5ae427a62419e8ae493f1d502edba13a7f"
    assert signature.sign("exempelhemlighet", 1767225600, BODY) == expected
    header = f"t=1767225600,v1={expected}"
    assert signature.verify(header, BODY, ["exempelhemlighet"], 1767225600 + 299)
    assert not signature.verify(header, BODY, ["exempelhemlighet"], 1767225600 + 301)


def _payload(**fields: object) -> dict[str, object]:
    return {
        "submission_id": "nl-1",
        "email": "anna@example.com",
        "consent_given": True,
        "consent_text_version": 1,
        **fields,
    }


@pytest.mark.parametrize("given", [False, "true", 1, None])
def test_consent_must_be_given_as_true(given: object) -> None:
    with pytest.raises(ValidationError):
        SignupPayload.model_validate(_payload(consent_given=given))


def test_unknown_fields_are_ignored_and_the_address_is_normalized() -> None:
    payload = SignupPayload.model_validate(_payload(email=" Anna@Example.COM ", newsletter="x"))
    assert address_of(payload) == "anna@example.com"
    assert address_of(SignupPayload.model_validate(_payload(email="inte en adress"))) is None


def test_only_the_current_and_the_previous_consent_text_are_accepted() -> None:
    endpoint = {
        "consent_text": "Ny text",
        "consent_text_version": 3,
        "previous_consent_text": "Gammal text",
    }
    assert consent_text_for(endpoint, 3) == "Ny text"
    assert consent_text_for(endpoint, 2) == "Gammal text"
    assert consent_text_for(endpoint, 1) is None
    assert consent_text_for(endpoint, 4) is None
    first = {"consent_text": "Text", "consent_text_version": 1, "previous_consent_text": None}
    assert consent_text_for(first, 0) is None


@pytest.mark.parametrize(
    "url", ["http://www.example.com/tack", "javascript:alert(1)", "https://", "https://a b.se"]
)
def test_the_redirect_url_must_be_https(url: str) -> None:
    with pytest.raises(ApiError):
        _redirect(url)
    assert _redirect(" https://www.example.com/tack ") == "https://www.example.com/tack"


@pytest.mark.parametrize("ref", ["", "abc", "0", "-3", "1.5"])
def test_the_confirmation_template_is_a_brevo_template_id(ref: str) -> None:
    with pytest.raises(ApiError):
        _template(ref)
    assert _template("12") == "12"
