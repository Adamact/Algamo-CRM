"""Which MailProvider serves a provider id (#67). Implementations register a factory:
Microsoft Graph in #69 (`register_mail_provider("microsoft", GraphMailProvider)`). With
`MAIL_PROVIDER_MODE=fake` (development and tests only, refused in production) every id is
served by FakeMailProvider.

Gmail's compose window (#124) is a `ComposeUrlProvider` (no mailbox, no token):
`register_compose_provider("google", GmailComposeProvider)`, the same in every mode."""

from collections.abc import Callable

from crm.core.config import Settings
from crm.mail.fake_provider import FakeMailProvider
from crm.mail.provider import ComposeUrlProvider, MailProvider

ProviderFactory = Callable[[Settings], MailProvider]

_FACTORIES: dict[str, ProviderFactory] = {}
# Compose-window providers (#124: Gmail): pure link builders, the same in every mode.
_COMPOSE: dict[str, Callable[[], ComposeUrlProvider]] = {}
_fake: FakeMailProvider | None = None


class UnknownMailProvider(LookupError):
    """No implementation is registered for the provider id (yet)."""


def register_mail_provider(provider_id: str, factory: ProviderFactory) -> None:
    _FACTORIES[provider_id] = factory


def registered_providers() -> dict[str, ProviderFactory]:
    return dict(_FACTORIES)


def get_mail_provider(provider_id: str, settings: Settings) -> MailProvider:
    global _fake
    if settings.mail_provider_mode == "fake":
        if _fake is None:
            _fake = FakeMailProvider()
        return _fake
    try:
        return _FACTORIES[provider_id](settings)
    except KeyError:
        raise UnknownMailProvider(provider_id) from None


def register_compose_provider(provider_id: str, factory: Callable[[], ComposeUrlProvider]) -> None:
    _COMPOSE[provider_id] = factory


def registered_compose_providers() -> dict[str, Callable[[], ComposeUrlProvider]]:
    return dict(_COMPOSE)


def get_compose_provider(provider_id: str) -> ComposeUrlProvider:
    try:
        return _COMPOSE[provider_id]()
    except KeyError:
        raise UnknownMailProvider(provider_id) from None
