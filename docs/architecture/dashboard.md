# Översikt (dashboard)

`/o/:orgSlug/oversikt` (#97): a fixed, responsive page with a filter bar, four KPI tiles and two widgets, then the funnel widgets (#98). It is not user-configurable. Goals (#99) add widgets to the same page and reuse the filter parsing. What every number means: [metrics.md](../metrics.md).

## Filters

`crm.dashboard.filters.parse_filters` validates the filter bar once per request and returns `DashboardFilters`; every dashboard query takes that object.

| API parameter | Values | Page URL (`?`) |
|:--|:--|:--|
| `pipeline_id` | one of the organization's pipelines; default: the default pipeline, else the first. Another organization's id is 404. | `pipeline` |
| `owner` (Ansvarig) | `all` (default), `me`, a user id. A user who is not a member matches nothing. | `ansvarig` = `alla`, `jag`, id |
| `period` | `this_month` (default), `last_month`, `this_quarter`, `this_year`, `last_12_months` (rolling), `custom` with `from` and `to` (inclusive, at most 3 660 days) | `period` = `denna-manad`, `forra-manaden`, `detta-kvartal`, `i-ar`, `senaste-12-manaderna`, `anpassad` with `fran`, `till` |

"Today" and the period's boundaries are dates in the organization's time zone (the calendar's, as in the follow-up engine). `Period.bounds(tz)` gives the half-open instant range for `timestamptz` columns. Invalid values are 422 `invalid_field` with `field` and `reason`.

## Endpoints

All are org endpoints (`records.read`, so Läsare see the dashboard too) under `/api/o/{org_slug}/dashboard/`, in `crm.api.dashboard`, with typed pydantic results in `crm.dashboard.queries`. They accept the whole filter bar and use what applies to them.

- `GET kpis`: Öppen pipeline (sum and count of deals in open stages), Vunnet i perioden (deals in a won stage with `closed_at` in the period) and Att följa upp idag (the Ansvarig's overdue and today follow-ups).
- `GET pipeline`: Pipeline per steg, "Nuläge": per stage in configured order, the count, the value and the weighted value (`coalesce(deal.probability, stage.probability, 0)`). The period does not apply. Won and lost stages count deals closed in the last 90 days, as on the kanban (#45); the page hides them unless "Visa vunna/förlorade" is on.
- `GET overdue-by-member`: per member with something overdue or due today: overdue and today follow-ups, the oldest overdue age in working days, and overdue tasks (open, due before today, #94). Most overdue first. `active: false` ("Inaktiv") for a deactivated member or one who may no longer own records.

### The funnel (#98)

The same filters plus `unit` (`company`, the default, or `contact`: "Räkna per", URL `rakna=kontakt`) and `inbound` (`true`: "Inkludera inkommande leads", URL `inkommande=1`). The period applies. Ansvarig is the sender of the first outreach. Code: `crm.dashboard.funnel` and `crm.dashboard.reply_rate`.

- `GET funnel`: the five steps with counts, the share of the step before and of the top, Svarsfrekvens, and the organization's name for the last step.
- `GET funnel/units?step=`: the companies or contacts of a step (at most 200, by name) for the drawer, each linked to its record.
- `GET reply-rate`: Kontaktade, Svarat, Svarsfrekvens, Svar per försök and Mediantid till svar in working days.
- `GET lead-sources`: the funnel per lead source plus Okänd, always with inbound leads.
- `GET`/`PUT /api/o/{org_slug}/settings/dashboard/funnel` (`crm.api.settings_dashboard`): the stage mapping (`pipeline_stages.funnel_step`) and the last step's name (`org_dashboard_settings`). Every member reads; `org.settings.update` saves.
  - A save is refused with 409 when the form is stale.
  - It writes field history: the stage's `funnel_step`, and the settings row.
  - It also writes one `org.settings_updated` audit row with `section: "dashboard"`.

Rates are `null` below 5 units, and the page shows "För lite data". One CTE query per request computes a row per unit of the cohort and aggregates it. The query runs with `enable_nestloop` off (`funnel.analytic`), because the planner cannot estimate the CTEs' sizes and a nested loop over 5 000 units is a minute, not milliseconds.

**Stage transitions.**
- `deal_stage_transitions` holds every stage a deal has entered. A trigger on `deals` (`deals_log_stage_transition`) writes a row whenever a deal is created or `stage_id` changes, in the same transaction, whoever changes it. The row carries `app.user_id`, as the history does.
- The table is append-only: `crm_app` may only insert and select, and `crm_block_hard_delete` stops the owner deleting rows.
- `crm backfill-stage-transitions [--org ID]` adds the transitions of changes from before the log, using the deals' field history (`crm.dashboard.stage_transitions`). It is idempotent. Run it once per environment after migration 0060.
- Until the backfill has run, the funnel also counts the stage each deal is in now.

### Mål (#99)

Code: `crm.dashboard.goals`, `crm.api.settings_goals`; migration `0071_org_goals.sql`.

- `org_goals`: name, pipeline (null: all), period (inclusive dates), target in öre and its currency, `include_in_kind`, `show_on_dashboard`. RLS, field history (`org_goal`) and soft delete ("Arkivera").
- `GET dashboard/goals`: one widget per live goal with `show_on_dashboard`, current goals first. The goals take **no filters**: each goal has its own pipeline and period.
  - **Säkrat**: won deals with `closed_at` inside the period (the organization's time zone), in the goal's currency and pipeline.
  - **Segments**: the live contributions (#49) per type: Pengar, Produkter, Tjänster, Rabatter. A deal without contributions counts its Årsvärde as Pengar.
  - **In-kind excluded**: with `include_in_kind = false` only money counts ("Endast pengar").
  - **I pipeline**: open deals whose expected close date is on or before the period's end (or unset), weighted by the deal's probability, else the stage's. It is 0 once the period has ended.
  - **Percent and dates**: the percent is rounded half up; above 100 % the bar is full and the card says "Målet är nått (112 %)". `status` is `upcoming`, `active` or `ended`, and `days_left` counts today.
  - **Senast säkrade**: the 5 latest counted won deals.
  - **Other currencies**: deals in another currency are counted per currency and never summed.
- `GET/POST /settings/goals`, `PATCH`/`DELETE /settings/goals/{id}`, `POST /settings/goals/{id}/restore`.
  - Every member reads; `org.settings.update` writes.
  - A save carries `expected_updated_at`; a stale one gets 409 `stale_write`.
  - Invalid input gets 422 `invalid_field` with `field` and `reason`. Another organization's pipeline is `not_found`.
  - Each write adds one `goal.*` audit row.

## Rules

- **Aggregates only.** Every number is a SQL aggregate (`GROUP BY`, `FILTER (WHERE …)`), filtered on `organization_id` on top of row-level security and on live rows (`deleted_at is null`). No raw rows reach the client.
- **Money** is the Årsvärde of the kanban (`deals_board.ANNUALIZED`: a monthly amount × 12), in öre, summed only in the pipeline's currency. Deals in another currency are counted but left out of every sum and returned per currency (`other_currency`), shown as "Ej inräknat: 2 affärer i EUR". There is no FX conversion. The page formats with `Intl.NumberFormat('sv-SE', { style: 'currency', currency, maximumFractionDigits: 0 })`.
- **Follow-ups match Följ upp idag (#90)**: open, not deleted, contact and deal not in the Papperskorg, due before (overdue) or on (today) the organization's date. A member's counts equal the queue filtered on that member. With Ansvarig "Alla" the KPI tile leaves out follow-ups of members who can no longer own records, as the queue lists those under "Utan aktiv ansvarig".
- **Links.** A bar or stage opens Affärer as a table filtered to the stage (and the Ansvarig) through the record table's URL overrides (`layout=table&f=…`), so the user's saved view is unchanged. A member row opens `follow-ups?ansvarig=<id>&sektion=forsenade` (Försenade expanded); admins get "Överlämna ansvar" (#31).

## Frontend

- `frontend/src/pages/DashboardPage.tsx`; the pieces in `frontend/src/features/dashboard/` (`FilterBar`, `KpiTiles`, `PipelineByStageChart`, `OverdueByMemberTable`, `FunnelChart`, `ReplyRateWidgets`, `LeadSourceTable`, `GoalWidget`, `urlState.ts`); the settings pages `frontend/src/pages/settings/FunnelSettingsPage.tsx` and `GoalsSettingsPage.tsx` (Inställningar → Mål); API in `frontend/src/api/dashboard.ts` and `frontend/src/api/goals.ts`; copy under `dashboard.*` in `sv.json`.
- Charts use Recharts with colours from the `--chart-*` tokens in `tokens.css`. The goal bar is plain CSS: one segment per contribution type (`--chart-series-1` to `-4`), with a striped, lighter "I pipeline" part and a legend that names each value. Dark steps are defined under `:root[data-theme='dark']`, validated against a dark surface, for when the app gets a dark theme.
- Below 768 px the bars become a list. "Visa som tabell" shows the same numbers as a table, for screen readers and copying.

## Performance

Measured locally with 5 000 deals and 2 000 open follow-ups in one organization (`tests/integration/dashboard/test_pipeline.py`): median 36 ms for `kpis`, 25 ms for `pipeline` and 22 ms for `overdue-by-member`, against a budget of 400 ms. CI runs the same test with a 2 s budget.

The funnel was measured with 5 000 companies, 5 000 contacts, 50 000 outreach events and 500 deals (`tests/integration/dashboard/test_funnel.py`): medians of 170–210 ms for `funnel`, about 345 ms for `reply-rate` and 150–230 ms for `lead-sources`, against a budget of 500 ms. CI has 2.5 s. The median time to reply counts working days for all pairs in one pass over the calendar (`WorkingCalendar.working_days_between_each`): one call per pair stepped through some 130 000 days and cost 120–150 ms.
