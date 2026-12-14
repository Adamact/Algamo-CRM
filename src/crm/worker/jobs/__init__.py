"""Job registry. To add jobs, create a module here that defines

    functions = [my_job, ...]   # @job()-decorated coroutines, enqueueable by name
    cron_jobs = [cron(...), ...]  # optional schedules (Europe/Stockholm)

and append it to JOB_MODULES. `crm.worker.main` and `crm enqueue` read only this registry.
"""

from types import ModuleType

from arq.cron import CronJob

from crm.worker.job import JobArgumentError, JobSpec, RegisteredJob, spec_of
from crm.worker.jobs import (
    api_housekeeping,
    attachment_sweep,
    calendar_sync,
    cleanup_auth,
    consent_ip_purge,
    esp_events,
    esp_sync,
    follow_ups,
    fortnox_tokens,
    gmail_sync,
    heartbeat,
    imap_sync,
    import_analyze,
    import_commit,
    import_retention,
    import_undo,
    inbound,
    mail_draft_lifecycle,
    mail_purge,
    mail_rematch,
    mail_subscriptions,
    mail_sync,
    membership_expiry,
    newsletter_signup_expiry,
    newsletter_signup_process,
    notifications,
    org_purge,
    outreach_batches,
    quote_expiry,
    retention_scan,
    support_access_expiry,
    webhooks,
)

JOB_MODULES: tuple[ModuleType, ...] = (
    heartbeat,
    cleanup_auth,
    mail_sync,
    imap_sync,
    gmail_sync,
    calendar_sync,
    mail_purge,
    mail_rematch,
    import_retention,
    import_analyze,
    import_commit,
    import_undo,
    retention_scan,
    membership_expiry,
    follow_ups,
    mail_draft_lifecycle,
    mail_subscriptions,
    consent_ip_purge,
    esp_events,
    esp_sync,
    inbound,
    newsletter_signup_process,
    newsletter_signup_expiry,
    notifications,
    org_purge,
    quote_expiry,
    api_housekeeping,
    support_access_expiry,
    webhooks,
    attachment_sweep,
    outreach_batches,
    fortnox_tokens,
)


class UnknownJob(JobArgumentError):
    """No job with this name is registered."""


def _collect() -> tuple[list[RegisteredJob], list[CronJob], dict[str, JobSpec]]:
    functions: list[RegisteredJob] = []
    cron_jobs: list[CronJob] = []
    registry: dict[str, JobSpec] = {}
    for module in JOB_MODULES:
        for fn in getattr(module, "functions", []):
            spec = spec_of(fn)
            if spec.name in registry:
                raise RuntimeError(f"duplicate job name {spec.name!r} in {module.__name__}")
            registry[spec.name] = spec
            functions.append(fn)
        cron_jobs.extend(getattr(module, "cron_jobs", []))
    return functions, cron_jobs, registry


FUNCTIONS, CRON_JOBS, REGISTRY = _collect()


def get_job(name: str) -> JobSpec:
    try:
        return REGISTRY[name]
    except KeyError:
        raise UnknownJob(f"unknown job {name!r}") from None
