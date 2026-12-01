"""The mail provider interface (#67): no send method anywhere, the shared contract suite
every implementation must pass (Fake now; Graph in #69/#74/#76), fixtures, settings and
log redaction."""

import inspect
import logging
from collections.abc import Callable
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from crm.core.config import Settings, get_settings
from crm.core.logging import REDACTED, redact
from crm.mail import provider as provider_module
from crm.mail.fake_provider import FakeMailProvider
from crm.mail.fixtures import seed_messages
from crm.mail.guards import assert_no_send_scope
from crm.mail.provider import (
    Address,
    CreatedDraft,
    DraftInput,
    MailProvider,
    ProviderContext,
    ProviderTokenSet,
)
from crm.mail.registry import get_mail_provider, registered_providers

CTX = ProviderContext(mail_account_id="acc-1", access_token="fake-access")  # noqa: S106


def sending_attributes(cls: type) -> list[str]:
    """Attribute names of a class or protocol that mention sending (R1)."""
    return [name for name in dir(cls) if "send" in name.lower()]


# Every implementation the contract suite runs against. #69 adds the Graph provider with
# a mocked transport here.
PROVIDER_FACTORIES: dict[str, Callable[[], MailProvider]] = {"fake": FakeMailProvider}


def test_the_interface_has_no_send_method() -> None:
    assert sending_attributes(MailProvider) == []
    for name in dir(provider_module):
        assert "send" not in name.lower(), name


@pytest.mark.parametrize("name", sorted(PROVIDER_FACTORIES))
def test_no_implementation_can_send(name: str) -> None:
    assert sending_attributes(type(PROVIDER_FACTORIES[name]())) == []


def test_registered_implementations_cannot_send() -> None:
    for provider_id, factory in registered_providers().items():
        assert sending_attributes(type(factory(get_settings()))) == [], provider_id


def test_the_check_catches_a_send_method() -> None:
    class SneakyProvider(FakeMailProvider):
        async def send_draft(self, ctx: ProviderContext, draft: CreatedDraft) -> None: ...

    assert sending_attributes(SneakyProvider) == ["send_draft"]


# --- the contract suite --------------------------------------------------------------


@pytest.fixture(params=sorted(PROVIDER_FACTORIES))
def provider(request: pytest.FixtureRequest) -> MailProvider:
    return PROVIDER_FACTORIES[request.param]()


def test_contract_is_a_mail_provider(provider: MailProvider) -> None:
    assert isinstance(provider, MailProvider)
    assert provider.id in ("microsoft", "google")
    for name in ("exchange_code", "refresh", "list_messages", "get_message", "create_draft"):
        assert inspect.iscoroutinefunction(getattr(provider, name)), name


def test_contract_authorization_url(provider: MailProvider) -> None:
    url = provider.build_authorization_url("state-123", "challenge-abc", "https://crm.test/cb")
    assert "state=state-123" in url and "challenge-abc" in url


async def test_contract_connect_and_refresh(provider: MailProvider) -> None:
    tokens, profile = await provider.exchange_code("kod1", "verifier", "https://crm.test/cb")
    assert tokens.access_token and tokens.refresh_token
    assert tokens.expires_at > datetime.now(UTC)
    assert_no_send_scope(list(tokens.granted_scopes))
    assert profile.provider_account_id and "@" in profile.email_address
    refreshed = await provider.refresh(tokens.refresh_token)
    assert refreshed.access_token != tokens.access_token
    # Tokens never show up in a repr (logs, error reports).
    assert tokens.access_token not in repr(tokens) and tokens.refresh_token not in repr(tokens)


async def test_contract_lists_a_folder_page_by_page(provider: MailProvider) -> None:
    seen: list[str] = []
    cursor: str | None = None
    while True:
        page = await provider.list_messages(CTX, "inbox", cursor, None)
        seen += [m.provider_message_id for m in page.messages]
        assert all(m.folder_id == "inbox" for m in page.messages)
        if not page.has_more:
            assert page.next_cursor is None
            break
        cursor = page.next_cursor
    assert len(seen) == len(set(seen)) >= 1
    sent = await provider.list_messages(CTX, "sentitems", None, None)
    assert all(not m.is_draft for m in sent.messages)


async def test_contract_since_filters_old_messages(provider: MailProvider) -> None:
    everything = await provider.list_messages(CTX, "inbox", None, None)
    future = await provider.list_messages(CTX, "inbox", None, datetime(2100, 1, 1, tzinfo=UTC))
    assert everything.messages and future.messages == ()


async def test_contract_get_message_with_and_without_body(provider: MailProvider) -> None:
    first = (await provider.list_messages(CTX, "inbox", None, None)).messages[0]
    bare = await provider.get_message(CTX, first.provider_message_id)
    full = await provider.get_message(
        CTX, first.provider_message_id, include_body=True, include_headers=True
    )
    assert bare.body_text is None and bare.headers is None
    assert full.provider_message_id == first.provider_message_id
    assert full.body_text is not None or full.body_preview


async def test_contract_drafts(provider: MailProvider) -> None:
    created = await provider.create_draft(
        CTX,
        DraftInput(
            to=(Address("bertil.bok@exempel-grossisten.example", "Bertil Bok"),),
            subject="Sponsring 2027",
            body_html="<p>Hej Bertil!</p>",
            body_text="Hej Bertil!",
            correlation_id="crm-draft-1",
        ),
    )
    assert await provider.get_draft_status(CTX, created) == "draft"
    link = await provider.get_draft_link(CTX, created)
    assert link.url.startswith("https://")
    missing = CreatedDraft(provider_message_id="does-not-exist")
    assert await provider.get_draft_status(CTX, missing) == "not_found"


async def test_the_fake_reports_a_draft_the_person_sent() -> None:
    fake = FakeMailProvider()
    created = await fake.create_draft(
        CTX, DraftInput(to=(), subject="Hej", body_html="", body_text="Hej")
    )
    fake.mark_draft_as_sent_by_user(created.provider_message_id)
    assert await fake.get_draft_status(CTX, created) == "sent"


# --- fixtures, settings, logging -------------------------------------------------------


def test_fixtures_use_fictional_addresses_only() -> None:
    for message in seed_messages():
        addresses = [message.from_, *message.to, *message.cc, *message.bcc]
        for address in filter(None, addresses):
            domain = address.address.rsplit("@", 1)[1]
            assert domain == "example.com" or domain.endswith((".example", ".test")), domain


def test_fake_mode_serves_every_provider_and_is_refused_in_production(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = get_settings().model_copy(update={"mail_provider_mode": "fake"})
    assert isinstance(get_mail_provider("microsoft", fake), FakeMailProvider)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("MAIL_PROVIDER_MODE", "fake")
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "true")
    with pytest.raises(ValidationError, match="MAIL_PROVIDER_MODE=fake"):
        Settings()


@pytest.mark.parametrize(
    "key",
    [
        "access_token",
        "refresh_token",
        "id_token",
        "code",
        "code_verifier",
        "client_secret",
        "authorization",
    ],
)
def test_token_keys_are_redacted_in_logs(key: str) -> None:
    assert redact("fiktivt-varde", key) == REDACTED
    assert redact({key: "fiktivt-varde"}) == {key: REDACTED}


def test_a_token_set_never_logs_its_tokens(caplog: pytest.LogCaptureFixture) -> None:
    tokens = ProviderTokenSet(
        "fake-access-abc", "fake-refresh-def", datetime(2026, 12, 1, tzinfo=UTC), ("openid",)
    )
    caplog.set_level(logging.INFO)
    logging.getLogger("crm.mail").info("tokens: %r", tokens)
    assert "fake-access-abc" not in caplog.text and "fake-refresh-def" not in caplog.text
