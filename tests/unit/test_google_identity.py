"""Which Google addresses may link or create a CRM account (#124, crm.auth.google).

Google's `email_verified` only proves ownership where Google is authoritative for the
address: a Workspace account (`hd`) or an address Google issues itself. A consumer Google
account registered on an outside address must not link (docs/adr/0004-gmail-scopes.md).
"""

import pytest

from crm.auth.google import email_authoritative, identity_from_claims


def _claims(**extra: object) -> dict[str, object]:
    return {"sub": "109876543210987654321", "email_verified": True, **extra}


@pytest.mark.parametrize(
    "email",
    ["anna.fiktiv@gmail.com", "anna.fiktiv@GMAIL.com", "bo.fiktiv@googlemail.com"],
)
def test_an_address_google_issues_is_verified_without_hd(email: str) -> None:
    identity = identity_from_claims(_claims(email=email))
    assert identity.email_verified is True
    assert identity.outside_domain is False


def test_a_workspace_account_is_verified() -> None:
    identity = identity_from_claims(_claims(email="anna@example.com", hd="example.com"))
    assert (identity.email_verified, identity.outside_domain) == (True, False)
    assert identity.hosted_domain == "example.com"


def test_a_workspace_address_on_a_secondary_domain_is_verified() -> None:
    # A Workspace can hold addresses on its own secondary domains; hd names the primary.
    identity = identity_from_claims(_claims(email="anna@second.example", hd="example.com"))
    assert identity.email_verified is True


@pytest.mark.parametrize("hd", [None, ""])
def test_a_consumer_account_on_an_outside_address_is_not_verified(hd: object) -> None:
    claims = _claims(email="anna.testsson@example.com")
    if hd is not None:
        claims["hd"] = hd
    identity = identity_from_claims(claims)
    assert identity.email_verified is False
    # Google did say email_verified: the refusal names the domain, not the address.
    assert identity.outside_domain is True


@pytest.mark.parametrize("verified", [False, "false", None])
def test_google_unverified_is_unverified_whatever_the_domain(verified: object) -> None:
    for extra in ({"email": "anna.fiktiv@gmail.com"}, {"email": "a@example.com", "hd": "x"}):
        identity = identity_from_claims(_claims(**extra, email_verified=verified))
        assert (identity.email_verified, identity.outside_domain) == (False, False)


def test_no_email_is_neither() -> None:
    identity = identity_from_claims(_claims(email=None))
    assert (identity.email, identity.email_verified, identity.outside_domain) == (
        None,
        False,
        False,
    )


@pytest.mark.parametrize(
    ("email", "hd", "expected"),
    [
        ("fiktiv@gmail.com.example", None, False),
        ("fiktiv@example.gmail.com.invalid", None, False),
        ("a@example.com", None, False),
        ("a@example.com", "example.com", True),
    ],
)
def test_email_authoritative(email: str, hd: str | None, expected: bool) -> None:
    assert email_authoritative(email, hd) is expected
