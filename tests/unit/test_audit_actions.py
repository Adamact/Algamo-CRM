import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from crm.audit.actions import CATALOG, AuditMetadata, UnknownAuditAction, validate_metadata
from crm.audit.ip import truncate_ip
from crm.audit.service import outcome_for

ROOT = Path(__file__).resolve().parents[2]
SV = json.loads((ROOT / "frontend/src/i18n/locales/sv.json").read_text(encoding="utf-8"))
AUDIT_TS = (ROOT / "frontend/src/lib/audit.ts").read_text(encoding="utf-8")


@pytest.mark.parametrize("action", sorted(CATALOG))
def test_every_action_has_a_swedish_label_and_a_model(action: str) -> None:
    area, verb = action.split(".")

    assert SV["audit"]["actions"][area][verb].strip()
    assert f"'{action}': 'audit.actions.{action}'" in AUDIT_TS
    assert issubclass(CATALOG[action], AuditMetadata)


def test_the_frontend_has_no_labels_for_unknown_actions() -> None:
    labelled = {
        f"{area}.{verb}" for area, verbs in SV["audit"]["actions"].items() for verb in verbs
    }

    assert labelled == set(CATALOG)


@pytest.mark.parametrize("action", sorted(CATALOG))
@pytest.mark.parametrize("key", ["token", "link", "password", "body", "Token"])
def test_every_model_rejects_secret_keys(action: str, key: str) -> None:
    with pytest.raises(ValidationError, match="must not contain"):
        validate_metadata(action, {key: "x"})


def test_secret_keys_are_rejected_at_any_depth() -> None:
    with pytest.raises(ValidationError, match="must not contain"):
        validate_metadata("member.invited", {"invite": {"link": "https://example.com/x"}})
    with pytest.raises(ValidationError, match="must not contain"):
        validate_metadata("member.invited", {"items": [{"token": "x"}]})


def test_a_model_cannot_declare_a_secret_field() -> None:
    with pytest.raises(TypeError, match="forbidden metadata field"):

        class Leaky(AuditMetadata):
            password: str


def test_metadata_is_validated_per_action() -> None:
    assert validate_metadata(
        "member.role_changed", {"from_role": "member", "to_role": "admin"}
    ) == {
        "from_role": "member",
        "to_role": "admin",
    }
    with pytest.raises(ValidationError):
        validate_metadata("member.role_changed", {"from_role": "member"})


def test_unknown_action_is_rejected() -> None:
    with pytest.raises(UnknownAuditAction):
        validate_metadata("member.teleported", {})


@pytest.mark.parametrize(
    ("host", "stored"),
    [
        ("203.0.113.57", "203.0.113.0"),
        ("192.0.2.255", "192.0.2.0"),
        ("2001:db8:abcd:12:3456::1", "2001:db8:abcd::"),
        ("::ffff:198.51.100.23", "198.51.100.0"),
        ("testclient", None),
        ("", None),
        (None, None),
    ],
)
def test_ips_are_truncated(host: str | None, stored: str | None) -> None:
    assert truncate_ip(host) == stored


@pytest.mark.parametrize(
    ("status", "outcome"),
    [(200, "success"), (204, "success"), (302, "success"), (401, "denied"), (403, "denied"),
     (404, "denied"), (409, "error"), (422, "error"), (500, "error"), (None, "error")],
)  # fmt: skip
def test_outcome_for_status(status: int | None, outcome: str) -> None:
    assert outcome_for(status) == outcome
