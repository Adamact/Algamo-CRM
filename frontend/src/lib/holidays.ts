/**
 * Catalogue keys for the holiday and afton keys of the backend calendar library
 * (`src/crm/calendar/holidays_se.py`), for tooltips such as "Julafton" next to a due date.
 */
export const HOLIDAY_LABEL_KEYS = {
  nyarsdagen: 'calendar.holidays.nyarsdagen',
  trettondedag_jul: 'calendar.holidays.trettondedag_jul',
  langfredagen: 'calendar.holidays.langfredagen',
  paskdagen: 'calendar.holidays.paskdagen',
  annandag_pask: 'calendar.holidays.annandag_pask',
  forsta_maj: 'calendar.holidays.forsta_maj',
  kristi_himmelsfardsdag: 'calendar.holidays.kristi_himmelsfardsdag',
  pingstdagen: 'calendar.holidays.pingstdagen',
  nationaldagen: 'calendar.holidays.nationaldagen',
  midsommardagen: 'calendar.holidays.midsommardagen',
  alla_helgons_dag: 'calendar.holidays.alla_helgons_dag',
  juldagen: 'calendar.holidays.juldagen',
  annandag_jul: 'calendar.holidays.annandag_jul',
  trettondagsafton: 'calendar.holidays.trettondagsafton',
  valborgsmassoafton: 'calendar.holidays.valborgsmassoafton',
  midsommarafton: 'calendar.holidays.midsommarafton',
  allhelgonaafton: 'calendar.holidays.allhelgonaafton',
  julafton: 'calendar.holidays.julafton',
  nyarsafton: 'calendar.holidays.nyarsafton',
} as const;

export type HolidayKey = keyof typeof HOLIDAY_LABEL_KEYS;
