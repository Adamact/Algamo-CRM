"""`crm user-create`, `user-set-password`, `user-deactivate` and `user-show` against a real
database."""

import json
import uuid
from collections.abc import Iterator

import psycopg
import pytest
from psycopg.rows import dict_row

from crm import cli
from crm.auth import passwords
from crm.core.config import get_settings
from crm.core.logging import configure_logging

from .conftest import HarnessDatabase

pytestmark = pytest.mark.integration

PASSWORD = "ett långt cli-lösenord"  # noqa: S105 - fictional test password


@pytest.fixture
def db_url(test_database: HarnessDatabase, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    monkeypatch.setenv("DATABASE_URL", test_database.app_url)
    get_settings.cache_clear()
    configure_logging(get_settings())
    yield test_database.app_url


def _answers(monkeypatch: pytest.MonkeyPatch, *answers: str) -> None:
    queue = list(answers)
    monkeypatch.setattr(cli.getpass, "getpass", lambda _prompt="": queue.pop(0))


def _user(url: str, email: str) -> dict[str, object] | None:
    with psycopg.connect(url, row_factory=dict_row) as conn:
        return conn.execute(
            "select id, display_name, password_hash, is_active from users where email = %s",
            (email,),
        ).fetchone()


def _events(out: str) -> list[dict[str, object]]:
    lines = [json.loads(line) for line in out.splitlines() if line.startswith("{")]
    return [line for line in lines if line.get("logger") == "crm.auth"]


def test_user_create_set_password_and_deactivate(
    db_url: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    email = f"admin-{uuid.uuid4().hex[:8]}@example.com"

    _answers(monkeypatch, PASSWORD, PASSWORD)
    assert cli.main(["user-create", "--email", email.upper(), "--name", "Första Admin"]) == 0
    user = _user(db_url, email)
    assert user is not None
    assert user["display_name"] == "Första Admin"
    assert passwords.verify_password(str(user["password_hash"]), PASSWORD).ok

    _answers(monkeypatch, "nytt långt lösenord", "nytt långt lösenord")
    assert cli.main(["user-set-password", "--email", email]) == 0
    changed = _user(db_url, email)
    assert changed is not None
    assert passwords.verify_password(str(changed["password_hash"]), "nytt långt lösenord").ok

    assert cli.main(["user-deactivate", "--email", email]) == 0
    deactivated = _user(db_url, email)
    assert deactivated is not None
    assert deactivated["is_active"] is False

    out = capsys.readouterr().out
    events = _events(out)
    assert [e["event"] for e in events] == [
        "auth.user_created",
        "auth.password_changed",
        "auth.sessions_revoked",
        "auth.user_deactivated",
        "auth.sessions_revoked",
    ]
    assert all(e["actor"] == "system:cli" for e in events)
    assert all(e["subject_user_id"] == str(user["id"]) for e in events)
    assert email not in out.lower()


def test_microsoft_only_user_has_no_password(db_url: str) -> None:
    email = f"ms-{uuid.uuid4().hex[:8]}@example.com"

    assert cli.main(["user-create", "--email", email, "--name", "Ms", "--microsoft-only"]) == 0

    user = _user(db_url, email)
    assert user is not None
    assert user["password_hash"] is None


@pytest.mark.parametrize(
    ("answers", "message"),
    [
        (("kort", "kort"), "at least 12"),
        (("ett långt lösenord", "ett annat lösenord"), "do not match"),
    ],
)
def test_user_create_rejects_bad_passwords(
    db_url: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    answers: tuple[str, str],
    message: str,
) -> None:
    email = f"bad-{uuid.uuid4().hex[:8]}@example.com"
    _answers(monkeypatch, *answers)

    assert cli.main(["user-create", "--email", email, "--name", "X"]) == 1

    assert message in capsys.readouterr().err
    assert _user(db_url, email) is None


def test_duplicate_and_unknown_emails_fail_cleanly(
    db_url: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    email = f"dup-{uuid.uuid4().hex[:8]}@example.com"
    assert cli.main(["user-create", "--email", email, "--name", "X", "--microsoft-only"]) == 0

    assert cli.main(["user-create", "--email", email, "--name", "X", "--microsoft-only"]) == 1
    assert "already exists" in capsys.readouterr().err

    assert cli.main(["user-deactivate", "--email", "nobody@example.com"]) == 1
    assert "No user" in capsys.readouterr().err


def test_password_is_never_an_argument() -> None:
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(
            ["user-create", "--email", "a@example.com", "--name", "A", "--password", "x"]
        )


def test_user_show_prints_the_id_for_platform_admin_ids(
    db_url: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    email = f"show-{uuid.uuid4().hex[:8]}@example.com"
    assert cli.main(["user-create", "--email", email, "--name", "X", "--microsoft-only"]) == 0
    user = _user(db_url, email)
    assert user is not None
    capsys.readouterr()

    assert cli.main(["user-show", "--email", email]) == 0
    out, err = capsys.readouterr()
    assert f"id:             {user['id']}" in out
    assert "platform admin: no" in out
    assert "PLATFORM_ADMIN_USER_IDS" in err

    monkeypatch.setenv("PLATFORM_ADMIN_USER_IDS", str(user["id"]))
    get_settings.cache_clear()
    assert cli.main(["user-show", "--email", email]) == 0
    assert "platform admin: yes" in capsys.readouterr().out

    assert cli.main(["user-show", "--email", "nobody@example.com"]) == 1
