"""Website newsletter signups (#143, crm.newsletter.signup).

`newsletter_signup_process(org_id, signup_id)`: enqueued by
POST /api/public/newsletter/signup/{endpoint_id}. Ids only: the signup row holds the
address encrypted until it is processed. Finds or creates the contact, records the
pending consent and asks the ESP to send its confirmation email. An ESP that is down is
retried; after the last attempt the signup is `failed`. A repeated job changes nothing.

The ESP client is `crm.esp.esp_client`; tests put a factory on the worker context
(`esp_factory`). Not reachable over HTTP.
"""

from typing import Any
from uuid import UUID

from crm.core.config import get_settings
from crm.esp import esp_client
from crm.newsletter.esp_sync import EspFactory
from crm.newsletter.signup import process_signup
from crm.security.keyring import keyring_from_settings
from crm.worker.job import JobContext, job

MAX_TRIES = 3


def esp_factory(ctx: JobContext) -> EspFactory:
    factory: EspFactory = ctx.get("esp_factory") or esp_client
    return factory


@job(org_scoped=True, max_tries=MAX_TRIES, timeout_seconds=120)
async def newsletter_signup_process(
    ctx: JobContext, *, org_id: str, signup_id: str
) -> dict[str, Any]:
    settings = get_settings()
    status = await process_signup(
        ctx["db"],
        settings,
        keyring_from_settings(settings),
        esp_factory(ctx),
        UUID(org_id),
        UUID(signup_id),
        final_attempt=int(ctx.get("job_try") or 1) >= MAX_TRIES,
    )
    return {"result": status or "already_processed"}


functions = [newsletter_signup_process]
