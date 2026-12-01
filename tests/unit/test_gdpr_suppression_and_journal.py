"""The suppression hash, the erasure journal and the settings they need (#116)."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from crm.core.config import ConfigError, get_settings, load_settings
from crm.gdpr import journal
from crm.gdpr.email_hash import SuppressionKeyMissing, email_hash, suppression_key
from crm.gdpr.erasure import address_forms, subject_hashes

ORG_A = uuid.UUID("11111111-1111-4111-8111-111111111111")
ORG_B = uuid.UUID("22222222-2222-4222-8222-222222222222")
KEY = "en-nyckel-för-spärrlistan-som-är-minst-32-tecken"


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    monkeypatch.setenv("GDPR_SUPPRESSION_KEY", KEY)
    get_settings.cache_clear()
    yield get_settings()
    get_settings.cache_clear()


def test_the_hash_is_per_organization_and_per_normalized_address(settings) -> None:  # type: ignore[no-untyped-def]
    value = email_hash(settings, ORG_A, "anna@exempel-å.example")

    assert len(value) == 64 and int(value, 16) >= 0
    # Case, whitespace and the punycode form of the domain are the same address.
    assert email_hash(settings, ORG_A, "  Anna@EXEMPEL-Å.example ") == value
    assert email_hash(settings, ORG_A, "anna@xn--exempel--h0a.example") == value
    # Another organization, or another address, gives an unrelated hash.
    assert email_hash(settings, ORG_B, "anna@exempel-å.example") != value
    assert email_hash(settings, ORG_A, "anne@exempel-å.example") != value
    with pytest.raises(ValueError, match="not an e-mail address"):
        email_hash(settings, ORG_A, "inte en adress")


def test_the_hash_depends_on_the_key(settings, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    value = email_hash(settings, ORG_A, "anna@example.com")
    monkeypatch.setenv("GDPR_SUPPRESSION_KEY", KEY + "-roterad")
    get_settings.cache_clear()

    assert email_hash(get_settings(), ORG_A, "anna@example.com") != value


def test_development_falls_back_to_a_key_derived_from_the_session_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("GDPR_SUPPRESSION_KEY", raising=False)
    get_settings.cache_clear()
    settings = get_settings()

    assert settings.gdpr_suppression_key is None
    assert len(suppression_key(settings)) == 32
    assert suppression_key(settings) != settings.session_secret.get_secret_value().encode()
    get_settings.cache_clear()


@pytest.mark.parametrize("env", ["staging", "production"])
def test_the_app_starts_without_the_key_but_nothing_is_hashed_under_a_stand_in(
    env: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APP_ENV", env)
    monkeypatch.setenv("APP_BASE_URL", "https://crm.example.com")
    monkeypatch.setenv("SESSION_SECRET", "en-riktig-sessionshemlighet-med-minst-32-tecken")
    monkeypatch.delenv("GDPR_SUPPRESSION_KEY", raising=False)

    settings = load_settings(env_file=None)  # no key: the app still starts

    assert settings.gdpr_suppression_key is None
    with pytest.raises(SuppressionKeyMissing):
        suppression_key(settings)
    with pytest.raises(SuppressionKeyMissing):
        email_hash(settings, ORG_A, "anna@example.com")
    # A key that is set must be a real one.
    monkeypatch.setenv("GDPR_SUPPRESSION_KEY", "för-kort")
    with pytest.raises(ConfigError, match="GDPR_SUPPRESSION_KEY"):
        load_settings(env_file=None)
    monkeypatch.setenv("GDPR_SUPPRESSION_KEY", KEY)
    assert len(email_hash(load_settings(env_file=None), ORG_A, "anna@example.com")) == 64


def test_subject_hashes_skip_what_is_not_an_address(settings) -> None:  # type: ignore[no-untyped-def]
    hashes = subject_hashes(
        settings, ORG_A, ["anna@example.com", "ANNA@example.com", "saknas", "bo@example.com"]
    )

    assert hashes == [
        email_hash(settings, ORG_A, "anna@example.com"),
        email_hash(settings, ORG_A, "bo@example.com"),
    ]


def test_address_forms_cover_unicode_and_punycode_domains() -> None:
    assert address_forms([" Anna@Exempel-Å.example "]) == [
        "anna@exempel-å.example",
        "anna@xn--exempel--h0a.example",
    ]
    assert address_forms(["saknas"]) == ["saknas"]


def _entry(at: datetime, contact: uuid.UUID | None = None) -> journal.JournalEntry:
    return journal.entry_for(uuid.uuid4(), ORG_A, contact or uuid.uuid4(), ["a" * 64], at)


def test_the_journal_appends_one_line_per_erasure_in_a_monthly_file(tmp_path: Path) -> None:
    directory = tmp_path / "ny" / "journal"  # created on first use
    november = _entry(datetime(2026, 11, 30, 23, 59, tzinfo=UTC))
    december = _entry(datetime(2026, 12, 1, 0, 0, 1, tzinfo=UTC))

    assert journal.append(directory, november).name == "2026-11.jsonl"
    journal.append(directory, december)
    journal.append(directory, _entry(december.erased_at + timedelta(hours=1)))

    assert sorted(p.name for p in directory.iterdir()) == ["2026-11.jsonl", "2026-12.jsonl"]
    lines = (directory / "2026-12.jsonl").read_text("utf-8").splitlines()
    assert len(lines) == 2
    assert json.loads(lines[0]) == {
        "erasure_id": str(december.erasure_id),
        "org_id": str(ORG_A),
        "contact_id": str(december.contact_id),
        "email_hashes": ["a" * 64],
        "erased_at": "2026-12-01T00:00:01+00:00",
    }
    assert next(iter(journal.read(directory))) == november
    assert [e.erased_at for e in journal.read(directory, december.erased_at)] == [
        december.erased_at,
        december.erased_at + timedelta(hours=1),
    ]


def test_a_line_cut_short_by_a_crash_is_skipped_and_counted(tmp_path: Path) -> None:
    entry = _entry(datetime(2026, 12, 1, 9, 0, tzinfo=UTC))
    journal.append(tmp_path, entry)
    with (tmp_path / "2026-12.jsonl").open("a", encoding="utf-8") as handle:
        handle.write('{"erasure_id": "avbruten\n\n')

    assert list(journal.read(tmp_path)) == [entry]
    assert journal.damaged_lines(tmp_path) == 1
    assert journal.damaged_lines(tmp_path / "saknas") == 0
    assert list(journal.read(tmp_path / "saknas")) == []


def test_an_unwritable_directory_raises_journal_error(tmp_path: Path) -> None:
    blocker = tmp_path / "en-fil"
    blocker.write_text("x", encoding="utf-8")

    with pytest.raises(journal.JournalError):
        journal.append(blocker / "journal", _entry(datetime(2026, 12, 1, tzinfo=UTC)))
