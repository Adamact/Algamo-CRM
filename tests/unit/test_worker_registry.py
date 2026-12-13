import importlib
import logging
import pkgutil
import subprocess
import sys
from typing import Any
from uuid import UUID

import arq
import pytest
from arq.worker import Retry

import crm.worker  # noqa: F401  (applies the crm: key prefix)
from crm import cli
from crm.core.logging import job_id_var, job_var, org_id_var
from crm.worker import jobs as registry
from crm.worker import keys
from crm.worker.job import (
    BACKOFF_BASE_CTX_KEY,
    JobArgumentError,
    JobSpec,
    backoff_seconds,
    job,
    spec_of,
)
from crm.worker.jobs import UnknownJob, get_job
from crm.worker.main import worker_settings
from crm.worker.queue import JobQueue, QueueUnavailable, job_arguments

ORG = UUID("00000000-0000-4000-8000-000000000001")


def _arq_modules() -> list[Any]:
    modules = [arq]
    for info in pkgutil.iter_modules(arq.__path__, "arq."):
        if info.name in {"arq.__main__", "arq.cli"}:
            continue
        modules.append(importlib.import_module(info.name))
    return modules


def test_no_arq_module_keeps_an_arq_key_prefix() -> None:
    # Fails if an arq upgrade adds a key constant (or a module importing one) that
    # apply_key_prefix() does not rewrite.
    leftovers = [
        f"{module.__name__}.{name} = {value!r}"
        for module in _arq_modules()
        for name, value in vars(module).items()
        if isinstance(value, str) and value.startswith("arq:")
    ]
    assert leftovers == []


def test_arq_key_constants_point_at_crm_prefix() -> None:
    for module in keys.ARQ_MODULES:
        for name, value in keys.ARQ_KEY_CONSTANTS.items():
            if hasattr(module, name):
                assert getattr(module, name) == value
    assert all(v.startswith(keys.KEY_PREFIX) for v in keys.ARQ_KEY_CONSTANTS.values())
    assert keys.QUEUE_NAME == "crm:queue"
    assert keys.HEARTBEAT_KEY.startswith(keys.KEY_PREFIX)


def test_builtin_jobs_are_registered() -> None:
    assert {"heartbeat", "cleanup_auth"} <= set(registry.REGISTRY)
    assert get_job("heartbeat") == JobSpec("heartbeat", False, 5, None)
    cron_names = {c.name for c in registry.CRON_JOBS}
    assert {"cron:heartbeat", "cron:cleanup_auth"} <= cron_names


def test_unknown_job_is_refused() -> None:
    with pytest.raises(UnknownJob):
        get_job("unknown_job")


def test_worker_settings_follow_the_issue() -> None:
    settings = worker_settings()
    assert settings["queue_name"] == "crm:queue"
    assert settings["max_jobs"] == 5
    assert settings["job_timeout"] == 300
    assert settings["max_tries"] == 5
    assert settings["keep_result"] == 3600
    assert str(settings["timezone"]) == "Europe/Stockholm"
    assert settings["job_completion_wait"] == 30
    assert settings["redis_settings"].database == 15  # from REDIS_URL in TEST_ENV
    names = {f.name for f in settings["functions"]}
    assert {"heartbeat", "cleanup_auth"} <= names


def test_jobs_enqueued_under_a_fixed_id_store_no_result() -> None:
    """arq refuses a job id while its result is stored (an hour by default), so a job that
    is enqueued again under the same id must not store one (#348)."""
    kept = {f.name: f.keep_result_s for f in worker_settings()["functions"]}
    for name in ("mail_sync_mailbox", "mail_subscribe_mailbox", "compute_follow_up_due"):
        assert get_job(name).repeatable, name
        assert kept[name] == 0, name
    # Everything else keeps the worker default.
    assert kept["heartbeat"] is None
    assert not get_job("heartbeat").repeatable


def test_backoff_is_exponential_and_capped() -> None:
    assert [backoff_seconds(t) for t in (1, 2, 3, 4)] == [10.0, 20.0, 40.0, 80.0]
    assert backoff_seconds(30) == 600.0
    assert backoff_seconds(2, base=0.5) == 1.0


def test_spec_of_rejects_plain_functions() -> None:
    async def plain(ctx: dict[str, Any]) -> None: ...

    with pytest.raises(TypeError):
        spec_of(plain)


@job(name="probe", org_scoped=True, max_tries=3)
async def probe(ctx: dict[str, Any], *, org_id: str, fail: bool = False) -> dict[str, Any]:
    if fail:
        raise RuntimeError("boom")
    return {"job": job_var.get(), "job_id": job_id_var.get(), "org_id": org_id_var.get()}


async def test_job_sets_and_resets_log_context() -> None:
    result = await probe({"job_id": "abc", "job_try": 1}, org_id=str(ORG))

    assert result == {"job": "probe", "job_id": "abc", "org_id": str(ORG)}
    assert (job_var.get(), job_id_var.get(), org_id_var.get()) == (None, None, None)


async def test_failing_job_retries_with_backoff_until_last_try(
    caplog: pytest.LogCaptureFixture,
) -> None:
    ctx = {"job_id": "abc", "job_try": 2, BACKOFF_BASE_CTX_KEY: 1.0}
    with pytest.raises(Retry) as retry:
        await probe(ctx, org_id=str(ORG), fail=True)
    assert retry.value.defer_score == 2000  # 2 s in ms

    with caplog.at_level(logging.ERROR), pytest.raises(RuntimeError):
        await probe({**ctx, "job_try": 3}, org_id=str(ORG), fail=True)
    assert "no retries left" in caplog.text


async def test_org_scoped_job_without_org_is_not_retried() -> None:
    with pytest.raises(JobArgumentError):
        await probe({"job_try": 1}, org_id="")


@pytest.fixture
def org_job(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setitem(registry.REGISTRY, "probe", probe.crm_job)
    return "probe"


def test_job_arguments_accept_ids(org_job: str) -> None:
    arguments = job_arguments(org_job, ORG, {"mailbox_id": ORG, "n": 3, "full": True})
    assert arguments == {"mailbox_id": str(ORG), "n": 3, "full": True, "org_id": str(ORG)}


@pytest.mark.parametrize(
    ("org_id", "kwargs"),
    [
        (None, {}),  # org-scoped job without org_id
        (ORG, {"body": {"text": "hej"}}),  # not an id
        (ORG, {"email": "kalle@example.test"}),  # personal data
        (ORG, {"note": "x" * 201}),  # too long for an id
        (ORG, {"_job_id": "x"}),  # reserved arq argument
    ],
)
def test_job_arguments_reject_non_ids(
    org_job: str, org_id: UUID | None, kwargs: dict[str, Any]
) -> None:
    with pytest.raises(JobArgumentError):
        job_arguments(org_job, org_id, kwargs)


def test_global_job_refuses_org_id() -> None:
    with pytest.raises(JobArgumentError):
        job_arguments("heartbeat", ORG, {})


async def test_enqueue_on_closed_queue_raises() -> None:
    with pytest.raises(QueueUnavailable):
        await JobQueue("redis://127.0.0.1:1/0").enqueue("heartbeat", org_id=None)


async def test_worker_status_unknown_when_queue_not_open() -> None:
    assert await JobQueue("redis://127.0.0.1:1/0").worker_status() == "unknown"


async def test_worker_status_unknown_when_redis_unreachable() -> None:
    queue = JobQueue("redis://127.0.0.1:1/0")
    await queue.open()
    try:
        assert await queue.worker_status() == "unknown"
    finally:
        await queue.close()


def test_cli_enqueue_refuses_unknown_job(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["enqueue", "unknown_job"]) == 2
    assert "unknown job" in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv",
    [
        ["enqueue", "heartbeat", "--arg", "novalue"],
        ["enqueue", "heartbeat", "--org", "not-a-uuid"],
        ["enqueue", "heartbeat", "--org", str(ORG)],
    ],
)
def test_cli_enqueue_refuses_bad_arguments(argv: list[str]) -> None:
    assert cli.main(argv) == 2


@pytest.mark.parametrize("module", ["crm.worker.main", "crm.worker.jobs", "crm.public_api"])
def test_each_entry_point_imports_on_its_own(module: str) -> None:
    """A fresh interpreter, as `crm worker` starts: no import cycle depends on another
    module having been imported first (#136: the API housekeeping job)."""
    result = subprocess.run(  # noqa: S603 - a fixed command
        [sys.executable, "-c", f"import {module}"], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr[-2000:]
