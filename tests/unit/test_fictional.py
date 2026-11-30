import random
import re
from typing import Any

import pytest

from crm import cli
from crm.core.config import get_settings
from crm.fictional import (
    FICTION_PHONE_RANGES,
    company_domain,
    company_name,
    email_for,
    fiction_phone,
    fictional_orgnr,
    has_swedish_letter,
    is_fiction_phone,
    is_reserved_domain,
    is_valid_orgnr_luhn,
    person_name,
    transliterate,
)
from crm.seed import runner
from crm.seed.runner import Seeder, SeedError, SeedRefused, check_target, order_seeders

N = 10_000


@pytest.fixture
def rng() -> random.Random:
    return random.Random(42)


def test_names_contain_swedish_letters_often(rng: random.Random) -> None:
    names = [" ".join(person_name(rng)) for _ in range(N)]
    share = sum(has_swedish_letter(n) for n in names) / N
    assert share >= 0.30


def test_emails_are_ascii_on_reserved_domains(rng: random.Random) -> None:
    domains = ["norrgrossisten.example", "demo-partner.test", "example.com", "x.example.org"]
    for _ in range(N):
        first, last = person_name(rng)
        email = email_for(first, last, rng.choice(domains))
        local, domain = email.split("@")
        assert re.fullmatch(r"[a-z0-9]+(\.[a-z0-9]+)*", local), email
        assert is_reserved_domain(domain)


def test_transliteration() -> None:
    assert transliterate("Åsa Öhman") == "asa ohman"
    assert transliterate("Jörgen Älvström") == "jorgen alvstrom"
    assert transliterate("René Müller") == "rene muller"
    assert email_for("Åsa", "Öhman", "norrgrossisten.example") == "asa.ohman@norrgrossisten.example"


@pytest.mark.parametrize("domain", ["algamo.se", "gmail.com", "example.se", "test.com", "exampl.e"])
def test_real_domains_are_refused(domain: str) -> None:
    assert not is_reserved_domain(domain)
    with pytest.raises(ValueError):
        email_for("Anna", "Berg", domain)


def test_phones_are_in_fiction_ranges(rng: random.Random) -> None:
    for _ in range(N):
        phone = fiction_phone(rng)
        national = re.sub(r"\D", "", phone)
        assert is_fiction_phone(national), phone
    assert fiction_phone(random.Random(1), mobile=True).startswith("070-174 06 ")


def test_fiction_ranges_are_the_ones_the_guardrail_uses() -> None:
    from guardrails import r2_data  # scripts/ is on the path via pyproject (pythonpath)

    assert r2_data.is_fiction_phone is is_fiction_phone


def test_orgnr_always_fails_luhn(rng: random.Random) -> None:
    for _ in range(N):
        orgnr = fictional_orgnr(rng)
        assert re.fullmatch(r"\d{6}-\d{4}", orgnr)
        assert not is_valid_orgnr_luhn(orgnr)


def test_luhn_validator_accepts_exactly_one_check_digit() -> None:
    # Of the ten possible last digits exactly one passes Luhn (no real number is written
    # down here: the valid one is found, not hard-coded).
    candidates = [f"551234-567{d}" for d in range(10)]
    assert sum(is_valid_orgnr_luhn(c) for c in candidates) == 1
    assert not is_valid_orgnr_luhn("not-a-number")


def test_company_names_are_made_up(rng: random.Random) -> None:
    for _ in range(1_000):
        name = company_name(rng)
        assert name.split()[0] in ("Demo", "Exempel", "Test", "Fiktiva")
        assert is_reserved_domain(company_domain(name))


def test_generators_are_deterministic() -> None:
    a, b = random.Random(7), random.Random(7)
    assert [fiction_phone(a) for _ in range(50)] == [fiction_phone(b) for _ in range(50)]


# --- runner -------------------------------------------------------------------------


async def _noop(ctx: Any) -> None: ...


def test_seeders_run_in_dependency_order() -> None:
    seeders = [
        Seeder("c", ("b",), _noop),
        Seeder("a", (), _noop),
        Seeder("b", ("a",), _noop),
    ]
    assert [s.name for s in order_seeders(seeders)] == ["a", "b", "c"]


def test_seeder_cycle_is_an_error() -> None:
    with pytest.raises(SeedError, match="cycle"):
        order_seeders([Seeder("a", ("b",), _noop), Seeder("b", ("a",), _noop)])


def test_unknown_dependency_is_an_error() -> None:
    with pytest.raises(SeedError, match="unknown"):
        order_seeders([Seeder("a", ("nope",), _noop)])


@pytest.fixture
def no_connections(monkeypatch: pytest.MonkeyPatch) -> None:
    async def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("db-seed opened a database connection")

    monkeypatch.setattr(runner.psycopg.AsyncConnection, "connect", refuse)


@pytest.mark.parametrize(
    "env",
    [
        {"APP_ENV": "production", "APP_BASE_URL": "https://crm.example.test"},
        {"MIGRATION_DATABASE_URL": "postgresql://crm_owner:x@127.0.0.1:5437/crm"},
        {"PRODUCTION_DB_NAME": "crm_test"},
        {"APP_ENV": "staging"},  # without SEED_USER_PASSWORD
    ],
)
def test_db_seed_refuses_before_connecting(
    env: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    no_connections: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()

    try:
        code = cli.main(["db-seed", "--reset"])
    except SystemExit as error:  # a production config error also stops before connecting
        code = int(error.code or 0)

    assert code != 0
    capsys.readouterr()


def test_dev_password_only_outside_staging(monkeypatch: pytest.MonkeyPatch) -> None:
    assert check_target(get_settings()).password == runner.DEV_SEED_PASSWORD
    monkeypatch.setenv("APP_ENV", "staging")
    staging_value = "staging-only-seed-value"
    monkeypatch.setenv("SEED_USER_PASSWORD", staging_value)
    get_settings.cache_clear()
    assert check_target(get_settings()).password == staging_value
    monkeypatch.delenv("SEED_USER_PASSWORD")
    get_settings.cache_clear()
    with pytest.raises(SeedRefused):
        check_target(get_settings())


def test_fiction_ranges_cover_five_series() -> None:
    assert len(FICTION_PHONE_RANGES) == 5
