"""Pipeline templates (#37): the stages each organization starts from.

One module so the pipeline editor (#46, "Utgå från mall") can reuse the definitions.
Template keys follow org creation (#28): `sales_b2b` (Försäljning), `sponsorship`
(Sponsring) and `empty` (Enkel). Stage keys are the same in every language; names follow
the organization's default locale.

Seeded rows get a `system_key` (#134): `pipelines.<template>` and `stages.<stage key>`. The
frontend shows them through the translation `systemValues.<system_key>` (a stage key means
the same stage in every template), until someone renames them.
"""

from dataclasses import dataclass
from uuid import UUID

from crm.kunder.templates import register_template_part
from crm.tenant.tx import Connection


@dataclass(frozen=True)
class StageTemplate:
    key: str
    sv: str
    en: str
    category: str  # open | won | lost
    probability: int
    # The step of the funnel on Översikt (#98): meeting | offer | won, or None.
    funnel_step: str | None = None

    @property
    def system_key(self) -> str:
        return f"stages.{self.key}"


@dataclass(frozen=True)
class PipelineTemplate:
    kind: str  # sales | sponsorship
    sv: str
    en: str
    stages: tuple[StageTemplate, ...]


def _open(
    key: str, sv: str, en: str, probability: int, funnel_step: str | None = None
) -> StageTemplate:
    return StageTemplate(key, sv, en, "open", probability, funnel_step)


WON = "won"
LOST = "lost"

PIPELINE_TEMPLATES: dict[str, PipelineTemplate] = {
    "sales_b2b": PipelineTemplate(
        "sales",
        "Försäljning",
        "Sales",
        (
            _open("new_lead", "Ny lead", "New lead", 10),
            _open("contacted", "Kontaktad", "Contacted", 20),
            _open("meeting_booked", "Möte bokat", "Meeting booked", 30, "meeting"),
            _open("demo_done", "Demo genomförd", "Demo done", 50, "meeting"),
            # An offert is only this stage; there is no offert entity (R7).
            _open("quote_sent", "Offert skickad", "Quote sent", 70, "offer"),
            _open("negotiation", "Förhandling", "Negotiation", 80, "offer"),
            StageTemplate("won", "Vunnen", "Won", WON, 100, "won"),
            StageTemplate("lost", "Förlorad", "Lost", LOST, 0),
        ),
    ),
    "sponsorship": PipelineTemplate(
        "sponsorship",
        "Sponsring",
        "Sponsorship",
        (
            _open("to_contact", "Att kontakta", "To contact", 5),
            _open("contacted", "Kontaktad", "Contacted", 15),
            _open("meeting", "Möte/presentation", "Meeting/pitch", 35, "meeting"),
            _open("proposal_sent", "Förslag skickat", "Proposal sent", 60, "offer"),
            _open("negotiation", "Förhandling", "Negotiation", 75, "offer"),
            StageTemplate("agreement_signed", "Avtal klart", "Agreement signed", WON, 100, "won"),
            StageTemplate("declined", "Avböjt", "Declined", LOST, 0),
        ),
    ),
    "empty": PipelineTemplate(
        "sales",
        "Affärer",
        "Deals",
        (
            _open("new", "Ny", "New", 10),
            _open("in_progress", "Pågående", "In progress", 40),
            _open("quote_sent", "Offert skickad", "Quote sent", 70, "offer"),
            StageTemplate("won", "Vunnen", "Won", WON, 100, "won"),
            StageTemplate("lost", "Förlorad", "Lost", LOST, 0),
        ),
    ),
}


async def seed_pipeline(conn: Connection, org_id: UUID, template: str) -> UUID | None:
    """Create the template's default pipeline unless the organization has one already
    (idempotent); returns the new pipeline's id."""
    cur = await conn.execute(
        "select 1 from pipelines where organization_id = %s and deleted_at is null limit 1",
        (org_id,),
    )
    if await cur.fetchone() is not None:
        return None
    cur = await conn.execute(
        "select default_locale, currency from organizations where id = %s", (org_id,)
    )
    org = await cur.fetchone()
    locale = org["default_locale"] if org else "sv"
    currency = (org["currency"] if org else None) or "SEK"
    spec = PIPELINE_TEMPLATES[template]
    name = spec.en if locale == "en" else spec.sv
    cur = await conn.execute(
        "insert into pipelines (organization_id, name, kind, is_default, currency, position,"
        " system_key) values (%s, %s, %s, true, %s, 0, %s) returning id",
        (org_id, name, spec.kind, currency, f"pipelines.{template}"),
    )
    row = await cur.fetchone()
    assert row is not None  # noqa: S101
    for position, stage in enumerate(spec.stages):
        await conn.execute(
            "insert into pipeline_stages (organization_id, pipeline_id, key, name, category,"
            " probability, position, funnel_step, system_key)"
            " values (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                org_id,
                row["id"],
                stage.key,
                stage.en if locale == "en" else stage.sv,
                stage.category,
                stage.probability,
                position,
                stage.funnel_step,
                stage.system_key,
            ),
        )
    if spec.kind == "sponsorship":
        # The funnel's last step is a sponsor, not a customer (#98).
        await conn.execute(
            "insert into org_dashboard_settings (id, organization_id, funnel_last_step_label)"
            " values (%s, %s, 'Sponsor') on conflict (id) do nothing",
            (org_id, org_id),
        )
    return row["id"]


def _part(template: str):  # type: ignore[no-untyped-def]
    async def seed(conn: Connection, org_id: UUID) -> None:
        await seed_pipeline(conn, org_id, template)

    return seed


for _template in PIPELINE_TEMPLATES:
    register_template_part(_template, _part(_template))
