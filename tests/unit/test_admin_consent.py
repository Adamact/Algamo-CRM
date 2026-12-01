"""Admin consent for locked-down tenants (#71): AADSTS mapping, the consent URL (never a
send scope, never `.default`), domain validation and the 14-day signed state."""

import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest

from crm.auth.oauth_state import StateInvalid, encode_state
from crm.core import clock
from crm.core.config import Settings, get_settings
from crm.core.errors import ApiError
from crm.mail import admin_consent as consent
from crm.mail.scopes import MICROSOFT_MAIL_SCOPES
from crm.security.forbidden_scopes import is_forbidden_scope

CLIENT_ID = "00000000-1111-2222-3333-444444444444"
TENANT = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.setenv("MICROSOFT_CLIENT_ID", CLIENT_ID)
    get_settings.cache_clear()
    yield get_settings()
    get_settings.cache_clear()


@pytest.mark.parametrize(
    ("error", "description", "expected"),
    [
        ("access_denied", "AADSTS65001: The user has not consented", "consent_required"),
        ("access_denied", "AADSTS90094: Admin consent is required", "admin_approval_required"),
        ("access_denied", "AADSTS90095: A request was sent to your admin", "request_sent"),
        ("access_denied", "AADSTS50105: The signed in user is not assigned", "not_assigned"),
        ("consent_required", "", "consent_required"),
        # The user pressed Cancel, or declined consent themselves: not this flow.
        ("access_denied", "", None),
        ("access_denied", "AADSTS65004: User declined to consent", None),
        ("server_error", "AADSTS500011: something else", None),
        (None, None, None),
    ],
)  # fmt: skip
def test_aadsts_codes_map_to_a_reason(
    error: str | None, description: str | None, expected: str | None
) -> None:
    assert consent.consent_reason(error, description) == expected


def test_every_reason_is_a_known_page_state() -> None:
    assert set(consent.AADSTS_REASONS) == {"65001", "90094", "90095", "50105"}
    assert {
        "consent_required",
        "admin_approval_required",
        "request_sent",
        "not_assigned",
    } == consent.REASONS


@pytest.mark.parametrize("tenant", [TENANT, "student.universitet.example", None])
def test_the_consent_url_has_exactly_the_allowed_scopes(
    settings: Settings, tenant: str | None
) -> None:
    url = urlsplit(consent.admin_consent_url(settings, tenant, "signerad.state"))

    assert url.netloc == "login.microsoftonline.com"
    assert url.path == f"/{tenant or 'organizations'}/v2.0/adminconsent"
    query = parse_qs(url.query)
    assert query["client_id"] == [CLIENT_ID]
    assert query["state"] == ["signerad.state"]
    assert query["redirect_uri"] == [
        settings.app_base_url.rstrip("/") + "/api/mail/microsoft/admin-consent/callback"
    ]
    scopes = query["scope"][0].split(" ")
    assert set(scopes) == {*MICROSOFT_MAIL_SCOPES, "profile"}
    # R1: nothing that can send, and never the catch-all scope.
    assert not any(is_forbidden_scope(scope) for scope in scopes)
    assert not any("send" in scope.lower() or scope.endswith(".default") for scope in scopes)


def test_the_consent_url_needs_a_configured_app() -> None:
    get_settings.cache_clear()
    unconfigured = get_settings().model_copy(update={"microsoft_client_id": None})
    with pytest.raises(ApiError) as refused:
        consent.admin_consent_url(unconfigured, TENANT, "s")
    assert refused.value.code == "not_configured"


@pytest.mark.parametrize(
    ("typed", "domain"),
    [
        ("student.universitet.example", "student.universitet.example"),
        ("  Student.Universitet.Example. ", "student.universitet.example"),
        ("asa.oberg@kar.example", "kar.example"),
    ],
)
def test_domains_are_normalized(typed: str, domain: str) -> None:
    assert consent.normalize_domain(typed) == domain


@pytest.mark.parametrize(
    "typed",
    ["", "universitet", "http://kar.example/", "a b.example", "x.example/../common", "-a.example"],
)
def test_malformed_domains_are_refused(typed: str) -> None:
    with pytest.raises(ApiError) as refused:
        consent.normalize_domain(typed)
    assert (refused.value.status, refused.value.code) == (422, "invalid_domain")


@pytest.mark.parametrize("typed", ["outlook.com", "Hotmail.se", " live.com."])
def test_personal_accounts_never_enter_the_flow(typed: str, settings: Settings) -> None:
    with pytest.raises(ApiError) as refused:
        consent.normalize_domain(typed)
    assert refused.value.code == "personal_account"
    with pytest.raises(ApiError) as refused:
        consent.admin_consent_url(settings, consent.CONSUMER_TENANT_ID, "s")
    assert refused.value.code == "personal_account"


def test_a_tenant_that_is_neither_id_nor_domain_is_refused(settings: Settings) -> None:
    with pytest.raises(ApiError):
        consent.admin_consent_url(settings, "common/../x", "s")


def test_the_state_round_trips_with_and_without_an_organization(settings: Settings) -> None:
    content = consent.ConsentState(
        organization_id=uuid.uuid4(),
        requested_by_user_id=uuid.uuid4(),
        consent_id=uuid.uuid4(),
        tenant_id=TENANT,
        domain="student.universitet.example",
    )
    assert consent.verify_state(settings, consent.sign_state(settings, content)) == content
    public = consent.verify_state(settings, consent.sign_state(settings))
    assert public == consent.ConsentState()


def test_the_state_expires_after_14_days(settings: Settings) -> None:
    start = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    with clock.freeze(start):
        state = consent.sign_state(settings)
    with clock.freeze(start + timedelta(days=13, hours=23)):
        consent.verify_state(settings, state)
    with clock.freeze(start + timedelta(days=14, minutes=1)), pytest.raises(StateInvalid) as old:
        consent.verify_state(settings, state)
    assert old.value.reason == "expired"


def test_forged_states_and_states_of_other_flows_are_rejected(settings: Settings) -> None:
    state = consent.sign_state(settings, consent.ConsentState(organization_id=uuid.uuid4()))
    body, signature = state.split(".")
    with pytest.raises(StateInvalid):
        consent.verify_state(settings, f"{body}x.{signature}")
    with pytest.raises(StateInvalid):
        consent.verify_state(settings, "")
    # A correctly signed state of the mailbox connection is not an admin consent state.
    other = encode_state(settings, {"n": "nonce", "p": "connect_mailbox", "iat": 1})
    with pytest.raises(StateInvalid) as wrong:
        consent.verify_state(settings, other)
    assert wrong.value.reason == "purpose"


def _row(status: str, tenant: str | None, requester: uuid.UUID) -> dict[str, object]:
    return {"status": status, "provider_tenant_id": tenant, "requested_by_user_id": requester}


def test_the_banner_is_only_for_the_affected_members() -> None:
    me, other = uuid.uuid4(), uuid.uuid4()
    granted = [_row("granted", TENANT, other)]
    waiting = {"status": "consent_required", "provider_tenant_id": TENANT}

    assert consent.shows_banner(granted, waiting, me)
    # Another tenant's mailbox, a working mailbox, or no approval yet: no banner.
    assert not consent.shows_banner(granted, {**waiting, "provider_tenant_id": "annan"}, me)
    assert not consent.shows_banner(granted, {**waiting, "status": "active"}, me)
    assert not consent.shows_banner([_row("requested", TENANT, me)], waiting, me)
    # Without a mailbox: only the member who asked IT.
    assert consent.shows_banner([_row("granted", TENANT, me)], None, me)
    assert not consent.shows_banner(granted, None, me)
