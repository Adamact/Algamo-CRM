"""`crm org-create` (#28): arguments, the system actor and the printed invitation link."""

import uuid
from typing import Any

import pytest

from crm import cli
from crm.core.errors import ApiError
from crm.tenant import org_creation
from crm.tenant.org_creation import CreatedOrganization, NewOrganization


class FakeDb:
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self.closed = False

    async def open(self) -> None:
        pass

    async def close(self) -> None:
        self.closed = True


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    seen: list[dict[str, Any]] = []

    async def fake_create(
        db: Any, spec: NewOrganization, *, admin_user_id: Any, request_id: Any = None
    ) -> CreatedOrganization:
        seen.append({"spec": spec, "admin_user_id": admin_user_id})
        if spec.slug == "upptagen":
            raise ApiError(409, "slug_taken")
        return CreatedOrganization(
            id=uuid.uuid4(),
            name=spec.name,
            slug=spec.slug,
            kind=spec.kind,
            default_locale=spec.locale,
            template=spec.template,
            owner_membership=False,
            invitation_id=uuid.uuid4(),
            invitation_email=spec.owner_email,
            invitation_token="fiktiv-token",  # noqa: S106 (a fake token)
        )

    monkeypatch.setattr("crm.core.db.Database", FakeDb)
    monkeypatch.setattr(org_creation, "create_organization", fake_create)
    return seen


def test_org_create_prints_the_invitation_link(
    calls: list[dict[str, Any]], capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.main(
        [
            "org-create",
            "--name",
            "Exempel Förening",
            "--slug",
            "exempel-forening",
            "--kind",
            "association",
            "--template",
            "sponsorship",
            "--owner-email",
            "agare@example.com",
        ]
    )

    assert code == 0
    [call] = calls
    assert call["admin_user_id"] is None  # the system, not a user
    assert call["spec"] == NewOrganization(
        name="Exempel Förening",
        slug="exempel-forening",
        kind="association",
        locale="sv",
        template="sponsorship",
        owner_email="agare@example.com",
    )
    out = capsys.readouterr().out
    assert "/invite/fiktiv-token" in out
    assert "nothing was sent" in out


def test_org_create_fails_with_the_error_code(
    calls: list[dict[str, Any]], capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.main(
        ["org-create", "--name", "X AB", "--slug", "upptagen", "--owner-email", "a@example.com"]
    )

    assert code == 1
    assert "slug_taken" in capsys.readouterr().err


def test_org_create_rejects_unknown_templates(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        cli.main(
            ["org-create", "--name", "X", "--owner-email", "a@example.com", "--template", "nope"]
        )
