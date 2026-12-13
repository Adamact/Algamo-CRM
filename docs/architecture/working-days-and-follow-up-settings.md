# Working days and follow-up settings

Each organization decides which days it works and how it follows up (#86). The follow-up engine (#87) reads these settings; the pages are Inställningar → Arbetsdagar and → Uppföljning.

## Tables

| Table | Rows | Entity type |
|:--|:--|:--|
| `org_calendar_settings` | one per organization: `working_weekdays` (ISO 1–7), `afton_rules` (`{afton key: "working" \| "non_working"}`) | `calendar_settings` |
| `org_non_working_days` | the organization's own closed periods (at most 92 days each, overlaps allowed, soft-deleted) | `non_working_range` |
| `org_follow_up_settings` | one per organization: waits, max attempts, reply scope, auto-create and default owner | `follow_up_settings` |
| `org_follow_up_stop_stages` | open deal stages that end automatic follow-up; a removal is a soft delete | `follow_up_stop_stage` |

- The two one-row tables use the organization's id as their own `id` (checked by a constraint). Ranges and stop stages hang on that row's timeline as child events (`settings.child.*`), so each settings page shows one Ändringshistorik.
- `afton_rules` is diffed per key: changing Julafton writes `field = 'afton_rules.julafton'`.
- New organizations get both rows from the organization-creation hook. An organization created before #86 has no rows: reads return the defaults (a GET never writes) and the first save inserts the default row and then updates it, so that save is recorded as field changes too.
- The time zone is the organization's own (`organizations.time_zone`, changed under Allmänt).
- Won and lost stages always end follow-up and are never stored. A stop stage whose pipeline stage is deleted is no longer listed.

## Reading the settings

```python
from crm.calendar.org_calendar import get_org_calendar
from crm.follow_ups.settings import get_follow_up_settings

today = clock.today(ZoneInfo(org_time_zone))  # the caller reads the clock, never crm.calendar
org_calendar = await get_org_calendar(conn, org_id, today)
settings = await get_follow_up_settings(conn, org_id)  # immutable; read it once per run
due = org_calendar.calendar.add_working_days(sent_on, settings.rules.first_wait_working_days)
```

`get_org_calendar` loads the live ranges within 400 days of `today`.

## API

All under `/api/o/{org_slug}`. Reads need `records.read`, writes `org.settings.update` (owners and admins).

| Endpoint | |
|:--|:--|
| `GET/PUT /settings/calendar` | weekdays and afton rules; PUT sends every weekday and the aftnar it changes, plus `expected_updated_at` (null while no row exists); a stale value is `409 stale_write` |
| `GET /settings/calendar/ranges?include_deleted=true`, `POST`, `PATCH /{id}`, `DELETE /{id}`, `POST /{id}/restore` | the organization's own periods; `422 range_end_before_start` / `range_too_long` |
| `GET /calendar/days?from=&to=` | `[{date, is_working, reason: {kind, key, label}}]` for date pickers, at most 400 days (`422 too_many_days`); default the next six weeks. Dates outside 1901-2199 are refused (`422 date_out_of_range`), also for the follow-up preview's `sent_on` |
| `GET /calendar/holidays?year=` | public holidays and aftnar, with `is_working` under the organization's rules |
| `GET /calendar/snooze-dates?due=` | the date each snooze preset (Imorgon, Om 2 arbetsdagar, Nästa vecka) gives a follow-up due `due`: counted from today when it is overdue or due today, from `due` when it is upcoming, so a preset never moves it earlier (#349) |
| `GET/PUT /settings/follow-ups` | every rule plus `stop_stage_ids` and `expected_updated_at`; a stage that is not a live open stage of this organization is `400 invalid_stage` |
| `GET /settings/follow-ups/preview?sent_on=` | the first follow-up date for an outreach sent that day (default today) |

Every save also writes `org.settings_updated` to the audit log with the section (`calendar`, `follow_ups`) and the changed keys.
