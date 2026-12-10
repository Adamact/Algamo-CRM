# Metric definitions

What the numbers on Översikt mean, exactly. The code: `crm.dashboard.queries` (#97), `crm.dashboard.funnel` and `crm.dashboard.reply_rate` (#98). How the page and its API are built: [architecture/dashboard.md](architecture/dashboard.md).

Every metric is scoped to the caller's organization and leaves out records in the Papperskorg. Dates and periods are in the organization's time zone.

## The funnel (Tratt)

**Unit ("Räkna per").**
- *Företag* (default): a company. A contact with no company when the outreach was logged counts as its own unit.
- *Kontaktperson*: every contact on its own.

A unit's company is the one recorded on the outreach event, not the contact's company today.

**Outreach.** Only non-voided outreach events count.
- A send is a `sent` event to a To recipient. A Cc recipient was not contacted.
- A reply is a `reply` event. Auto-replies (`auto_reply`) and bounces (`bounce`) are other event types and never count.

**Cohort (Kontaktade).** The units whose **first ever** send falls in the period. A unit first contacted earlier is not in the cohort, even if it is contacted again or replies in the period.
- **Ansvarig** filters on the member who made that first send.
- **Inkludera inkommande leads** also counts units created in the period that have a lead source ("Hur hittade du oss?") and no send before they were created.
  - With Räkna per Kontaktperson, the lead source is the contact's company's.
  - An inbound lead's Ansvarig is the record's owner.
  - Its starting point is when it was created.

**Steps.** Each step also counts every unit of the steps after it, so a customer always counts as Svarat. The steps are:
1. **Kontaktade**: the cohort.
2. **Svarat**: a reply after the unit's first send (for an inbound lead: after it was created), or any later step.
3. **Möte**: a linked deal ever entered a stage of the chosen pipeline mapped to Möte, or to a later step.
4. **Offert**: the same, for Offert or a later step.
5. **Kund** (or the organization's own name, for example "Sponsor"): the same, for Kund.

**Linked deals.**
- A company's deals are the deals of that company.
- A contact's deals are the deals that name the contact as their contact.

**When a deal entered a stage.** "Ever entered" comes from the stage transition log (`deal_stage_transitions`), plus the stage the deal is in now. So a deal that went Möte → Offert → Förlorad still counts in Möte and Offert. Deals in the Papperskorg do not count.

**Stage mapping.** Admins map stages under Inställningar → Översikt ("Steg i tratten"); several stages can map to the same step. The pipeline templates start with:

| Step | Försäljning | Sponsring |
|:--|:--|:--|
| Möte | Möte bokat, Demo genomförd | Möte/presentation |
| Offert | Offert skickad, Förhandling | Förslag skickat, Förhandling |
| Kund | Vunnen | Avtal klart |

A won stage created later starts mapped to Kund.

**Rates.**
- *Av kontaktade*: a step's count divided by Kontaktade.
- *Från föregående*: a step's count divided by the step before it.
- *Svarsfrekvens*: Svarat divided by Kontaktade.

All are hidden below **5 units** ("För lite data – minst 5 kontaktade behövs"). Percentages are formatted as `40 %` (`Intl.NumberFormat('sv-SE', { style: 'percent' })`).

## Svar per försök

This covers the units reached by outreach; inbound leads have no sends to count.

**Which sends count.** For each unit: every send from its first one up to its first reply.

**A send's attempt:**
- If the send fulfilled an automatic follow-up, the attempt is that follow-up's attempt number (#87). The send that answers follow-up 2 is "Uppföljning 2".
- Otherwise, the attempt is the number of earlier sends: the first send is "Första utskicket", and a second send without a follow-up is attempt 1.
- Attempt 3 and above form one bucket, "Uppföljning 3+".

**Counts per bucket.**
- *Nådda*: the units that got a send of that attempt.
- *Svar*: the units whose first reply came after a send of that attempt, which is the latest send before the reply.

A reply after follow-up 2 counts in "Uppföljning 2". The rate per bucket is Svar / Nådda, hidden below 5 Nådda.

## Mediantid till svar

The median, over the units of the cohort that replied, of the working days from the unit's first send to its first reply.
- It uses the organization's calendar (#86), so weekends, helgdagar and aftnar set as non-working do not count.
- Working days are counted after the send's date, up to and including the reply's date. A send on Friday answered on Monday took 1 working day. A send on 23 December 2026 answered on 28 December took 1 (Julafton, Juldagen and the weekend are skipped).

## Per källa

The funnel per lead source, always with inbound leads (most demos start inbound), whatever the toggle says.
- There is one row per lead-source option, plus any value units still have from an option no longer offered, plus **Okänd** for units without a source.
- The rows add up to the total.
- The source is the company's current lead source; for a contact, it is the contact's company's.

## Pipeline and tiles (#97)

See [architecture/dashboard.md](architecture/dashboard.md#rules): Öppen pipeline, Vunnet i perioden, Att följa upp idag, Pipeline per steg and Försenade uppföljningar per användare.
