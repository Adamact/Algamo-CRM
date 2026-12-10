# Översikt (dashboard)

`/o/:orgSlug/oversikt` (#97): a fixed, responsive page with a filter bar, four KPI tiles and two widgets. It is not user-configurable. Funnel and reply rate (#98) and goals (#99) add widgets to the same page and reuse the filter parsing.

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

## Rules

- **Aggregates only.** Every number is a SQL aggregate (`GROUP BY`, `FILTER (WHERE …)`), filtered on `organization_id` on top of row-level security and on live rows (`deleted_at is null`). No raw rows reach the client.
- **Money** is the Årsvärde of the kanban (`deals_board.ANNUALIZED`: a monthly amount × 12), in öre, summed only in the pipeline's currency. Deals in another currency are counted but left out of every sum and returned per currency (`other_currency`), shown as "Ej inräknat: 2 affärer i EUR". There is no FX conversion. The page formats with `Intl.NumberFormat('sv-SE', { style: 'currency', currency, maximumFractionDigits: 0 })`.
- **Follow-ups match Följ upp idag (#90)**: open, not deleted, contact and deal not in the Papperskorg, due before (overdue) or on (today) the organization's date. A member's counts equal the queue filtered on that member. With Ansvarig "Alla" the KPI tile leaves out follow-ups of members who can no longer own records, as the queue lists those under "Utan aktiv ansvarig".
- **Links.** A bar or stage opens Affärer as a table filtered to the stage (and the Ansvarig) through the record table's URL overrides (`layout=table&f=…`), so the user's saved view is unchanged. A member row opens `follow-ups?ansvarig=<id>&sektion=forsenade` (Försenade expanded); admins get "Överlämna ansvar" (#31).

## Frontend

- `frontend/src/pages/DashboardPage.tsx`; the pieces in `frontend/src/features/dashboard/` (`FilterBar`, `KpiTiles`, `PipelineByStageChart`, `OverdueByMemberTable`, `urlState.ts`); API in `frontend/src/api/dashboard.ts`; copy under `dashboard.*` in `sv.json`.
- Charts use Recharts with colours from the `--chart-*` tokens in `tokens.css`. Dark steps are defined under `:root[data-theme='dark']`, validated against a dark surface, for when the app gets a dark theme.
- Below 768 px the bars become a list. "Visa som tabell" shows the same numbers as a table, for screen readers and copying.

## Performance

Measured locally with 5 000 deals and 2 000 open follow-ups in one organization (`tests/integration/dashboard/test_pipeline.py`): median 36 ms for `kpis`, 25 ms for `pipeline` and 22 ms for `overdue-by-member`, against a budget of 400 ms. CI runs the same test with a 2 s budget.
