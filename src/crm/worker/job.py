"""The `@job` decorator: retries with exponential backoff and job logging context.

Every job function is `async def name(ctx, **ids) -> ...` and is decorated with `@job()`:

    @job(org_scoped=True)
    async def mail_sync(ctx: JobContext, *, org_id: str, mailbox_id: str) -> None: ...

- Any exception except `JobArgumentError` is retried with `Retry(defer=...)` and exponential
  backoff (10 s, 20 s, 40 s, 80 s by default) until `max_tries` attempts have been made; the
  last failure is logged and the job fails.
- While the job runs, every log line carries `job`, `job_id` and (for org-scoped jobs)
  `org_id`.
- Org-scoped jobs must receive `org_id`; they open the org-scoped transaction themselves
  (helper from the tenancy epic, #16).
- A job enqueued again and again under one fixed `_job_id` sets `repeatable=True`: arq
  refuses an id while its result is stored, so such a job stores none and the id is free
  as soon as the run ends (#348).
"""

import functools
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol

from arq.worker import Retry

from crm.core.logging import job_id_var, job_var, org_id_var

logger = logging.getLogger("crm.worker")

JobContext = dict[str, Any]
JobCoroutine = Callable[..., Awaitable[Any]]

DEFAULT_MAX_TRIES = 5
DEFAULT_BACKOFF_BASE_SECONDS = 10.0
MAX_BACKOFF_SECONDS = 600.0
# Tests set a small base through the worker ctx so retries finish quickly.
BACKOFF_BASE_CTX_KEY = "retry_backoff_base_seconds"


class JobArgumentError(ValueError):
    """A job was called or enqueued with invalid arguments. Never retried."""


@dataclass(frozen=True)
class JobSpec:
    name: str
    org_scoped: bool
    max_tries: int
    timeout_seconds: float | None
    # True: the result is not stored, so the same `_job_id` can be enqueued again at once.
    repeatable: bool = False


class RegisteredJob(Protocol):
    __name__: str
    crm_job: JobSpec

    def __call__(self, ctx: JobContext, *args: Any, **kwargs: Any) -> Awaitable[Any]: ...


def backoff_seconds(job_try: int, base: float = DEFAULT_BACKOFF_BASE_SECONDS) -> float:
    """Delay before attempt `job_try + 1`: base, 2·base, 4·base, … capped at 10 minutes."""
    return float(min(base * 2 ** max(job_try - 1, 0), MAX_BACKOFF_SECONDS))


def job(
    *,
    name: str | None = None,
    org_scoped: bool = False,
    max_tries: int = DEFAULT_MAX_TRIES,
    timeout_seconds: float | None = None,
    repeatable: bool = False,
) -> Callable[[JobCoroutine], RegisteredJob]:
    """Register a coroutine as a CRM background job (see module docstring)."""

    def decorate(fn: JobCoroutine) -> RegisteredJob:
        spec = JobSpec(
            name=name or fn.__name__,
            org_scoped=org_scoped,
            max_tries=max_tries,
            timeout_seconds=timeout_seconds,
            repeatable=repeatable,
        )

        @functools.wraps(fn)
        async def wrapper(ctx: JobContext, *args: Any, **kwargs: Any) -> Any:
            org_id = kwargs.get("org_id")
            tokens = (
                job_var.set(spec.name),
                job_id_var.set(str(ctx.get("job_id")) if ctx.get("job_id") else None),
                org_id_var.set(str(org_id) if org_id else None),
            )
            try:
                if spec.org_scoped and not org_id:
                    raise JobArgumentError(f"job {spec.name} is org-scoped and needs org_id")
                return await fn(ctx, *args, **kwargs)
            except (Retry, JobArgumentError):
                raise
            except Exception as error:
                job_try = int(ctx.get("job_try") or 1)
                if job_try < spec.max_tries:
                    base = float(ctx.get(BACKOFF_BASE_CTX_KEY, DEFAULT_BACKOFF_BASE_SECONDS))
                    delay = backoff_seconds(job_try, base)
                    logger.warning(
                        "job failed, will retry",
                        extra={
                            "attempt": job_try,
                            "max_tries": spec.max_tries,
                            "retry_in_s": delay,
                            "error": type(error).__name__,
                        },
                    )
                    raise Retry(defer=delay) from error
                logger.error(
                    "job failed, no retries left",
                    exc_info=True,
                    extra={"attempt": job_try, "max_tries": spec.max_tries},
                )
                raise
            finally:
                org_id_var.reset(tokens[2])
                job_id_var.reset(tokens[1])
                job_var.reset(tokens[0])

        wrapper.__name__ = spec.name
        wrapper.__qualname__ = spec.name
        wrapper.crm_job = spec  # type: ignore[attr-defined]
        return wrapper  # type: ignore[return-value]

    return decorate


def spec_of(fn: Callable[..., Any]) -> JobSpec:
    spec = getattr(fn, "crm_job", None)
    if not isinstance(spec, JobSpec):
        raise TypeError(f"{fn!r} is not decorated with @job()")
    return spec
