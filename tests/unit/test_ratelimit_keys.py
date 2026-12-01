"""Rate limiter keys, buckets and the RATE_LIMITS override (#109)."""

import pytest
from pydantic import ValidationError

from crm.core.config import Settings, get_settings
from crm.security.ratelimit import DEFAULTS, Limit, ip_id, limits, rate_limit, window_key


def test_keys_are_prefixed_and_windowed() -> None:
    assert window_key("export", "user", "u1", 3600, 7_250.0) == "crm:rl:export:user:u1:7200"
    assert (
        window_key("export", "user", "u1", 60, 7_250.0, namespace="test-1")
        == "crm:rl:test-1:export:user:u1:7200"
    )


def test_ip_ids_hash_the_prefix_and_never_contain_the_address() -> None:
    settings = get_settings()
    same_office = ip_id(settings, "203.0.113.57"), ip_id(settings, "203.0.113.200")
    assert same_office[0] == same_office[1]  # one /24, one counter
    assert ip_id(settings, "198.51.100.7") != same_office[0]
    for ident in same_office:
        assert "203" not in ident and "113" not in ident
        assert len(ident) == 32


def test_rate_limits_overrides_a_default_bucket() -> None:
    settings = get_settings().model_copy(
        update={"rate_limits": {"export": {"limit": 25}, "api_default": {"window_seconds": 30}}}
    )
    merged = limits(settings)
    assert merged["export"] == Limit(25, 3600, "user")
    assert merged["api_default"] == Limit(600, 30, "user")
    assert merged["import"] == DEFAULTS["import"]


@pytest.mark.parametrize(
    "value",
    [
        '{"no_such_bucket": {"limit": 1}}',
        '{"export": {"limit": 0}}',
        '{"export": {"per": "ip"}}',
    ],
)
def test_invalid_rate_limits_are_refused(value: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RATE_LIMITS", value)
    with pytest.raises(ValidationError, match="rate_limits"):
        Settings()


def test_rate_limits_is_read_as_json(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RATE_LIMITS", '{"export": {"limit": 3, "window_seconds": 60}}')
    assert Settings().rate_limits == {"export": {"limit": 3, "window_seconds": 60}}


def test_every_bucket_of_the_issue_exists() -> None:
    assert {
        "export": (10, 3600, "user"),
        "org_export": (3, 86_400, "org"),
        "gdpr_export": (10, 3600, "user"),
        "gdpr_erasure": (20, 3600, "org"),
        "import": (20, 3600, "org"),
        "draft_create": (30, 60, "user"),
        "invite_create": (30, 3600, "org"),
        "invite_accept": (10, 600, "ip"),
        "public_default": (60, 60, "ip"),
        "api_default": (600, 60, "user"),
    }.items() <= {(k, (v.limit, v.window_seconds, v.per)) for k, v in DEFAULTS.items()}


def test_unknown_buckets_cannot_be_used() -> None:
    with pytest.raises(ValueError, match="unknown rate limit bucket"):
        rate_limit("nope")
