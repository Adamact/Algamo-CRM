"""The deploy's CI gate (#193): scripts/check_ci.py."""

import pytest

import check_ci
from check_ci import ci_problems, repository


def run(name: str, status: str = "completed", conclusion: str | None = "success") -> dict:
    return {"name": name, "status": status, "conclusion": conclusion}


@pytest.mark.parametrize(
    ("remote", "expected"),
    [
        ("https://github.com/exempel/crm.git\n", "exempel/crm"),
        ("https://github.com/exempel/crm", "exempel/crm"),
        ("git@github.com:exempel/crm.git", "exempel/crm"),
        ("ssh://git@github.com/exempel/crm-app.git", "exempel/crm-app"),
        ("/srv/git/crm.git", None),
        ("https://gitlab.example.test/exempel/crm.git", None),
        ("", None),
    ],
)
def test_the_repository_comes_from_the_origin_remote(remote: str, expected: str | None) -> None:
    assert repository(remote) == expected


def test_all_passed_skipped_or_neutral_is_green() -> None:
    runs = [
        run("backend-test"),
        run("frontend", conclusion="skipped"),
        run("x", conclusion="neutral"),
    ]

    assert ci_problems(runs) == []


def test_a_commit_without_check_runs_is_not_green() -> None:
    assert ci_problems([]) == ["no check runs: CI has not run for this commit"]


@pytest.mark.parametrize(
    ("bad", "problem"),
    [
        (run("migrations", conclusion="failure"), "migrations: failure"),
        (run("audit", conclusion="cancelled"), "audit: cancelled"),
        (run("audit", conclusion="timed_out"), "audit: timed_out"),
        (run("frontend", status="in_progress", conclusion=None), "frontend: still in_progress"),
        (run("frontend", status="queued", conclusion=None), "frontend: still queued"),
    ],
)
def test_a_failed_or_unfinished_check_is_not_green(bad: dict, problem: str) -> None:
    assert ci_problems([run("backend-test"), bad]) == [problem]


def test_main_refuses_without_asking_github_when_the_argument_is_not_a_sha(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def no_network(repo: str, sha: str) -> list[dict]:
        raise AssertionError("must not be called")

    monkeypatch.setattr(check_ci, "fetch_check_runs", no_network)

    assert check_ci.main(["check_ci.py", "main"]) == 2
    assert check_ci.main(["check_ci.py"]) == 2


def test_main_exit_codes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sha = "a" * 40
    monkeypatch.setattr(check_ci, "fetch_check_runs", lambda repo, sha: [run("backend-test")])
    assert check_ci.main(["check_ci.py", sha]) == 0

    monkeypatch.setattr(
        check_ci, "fetch_check_runs", lambda repo, sha: [run("frontend", conclusion="failure")]
    )
    assert check_ci.main(["check_ci.py", sha]) == 1
    assert "frontend: failure" in capsys.readouterr().err

    def offline(repo: str, sha: str) -> list[dict]:
        raise TimeoutError("timed out")

    monkeypatch.setattr(check_ci, "fetch_check_runs", offline)
    assert check_ci.main(["check_ci.py", sha]) == 1
    assert "could not ask GitHub" in capsys.readouterr().err
