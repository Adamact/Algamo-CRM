import { useQuery } from '@tanstack/react-query';
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { CalendarDay, NonWorkingReason } from '@/api/calendar';
import { api } from '@/lib/api';
import { HOLIDAY_LABEL_KEYS, type HolidayKey } from '@/lib/holidays';
import { orgPath, useOrg } from '@/org/useOrg';

import { shortDay } from './useFollowUpMutations';
import { intlLocale } from '@/i18n/locale';

const WEEKS = 6;
const DAY_MS = 24 * 60 * 60 * 1000;

const WEEKDAY = () => new Intl.DateTimeFormat(intlLocale(), { weekday: 'short', timeZone: 'UTC' });
const MONTH = () =>
  new Intl.DateTimeFormat(intlLocale(), { month: 'long', year: 'numeric', timeZone: 'UTC' });

/** `december 2026` or `december 2026 – januari 2027`: what the six weeks span. */
function monthsOf(from: string, to: string): string {
  const first = MONTH().format(new Date(`${from}T00:00:00Z`));
  const last = MONTH().format(new Date(`${to}T00:00:00Z`));
  return first === last ? first : `${first} – ${last}`;
}

function iso(date: Date): string {
  return date.toISOString().slice(0, 10);
}

/** The Monday of the week `isoDate` is in. */
function mondayOf(isoDate: string): Date {
  const date = new Date(`${isoDate}T00:00:00Z`);
  const weekday = (date.getUTCDay() + 6) % 7;
  return new Date(date.getTime() - weekday * DAY_MS);
}

interface WorkingDayPickerProps {
  /** Today in the organization's time zone (YYYY-MM-DD); earlier days cannot be picked. */
  today: string;
  /** `confirmed` is true when the member accepted a day off. */
  onPick: (date: string, confirmed: boolean) => void;
}

/**
 * **Välj datum…** (#91): six weeks of the organization's working-day calendar (#86). Days
 * off are greyed out with the reason as a tooltip ("Julafton"); picking one asks first.
 */
export function WorkingDayPicker({ today, onPick }: WorkingDayPickerProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const [page, setPage] = useState(0);
  const [asking, setAsking] = useState<CalendarDay | null>(null);
  const start = useMemo(
    () => new Date(mondayOf(today).getTime() + page * WEEKS * 7 * DAY_MS),
    [today, page],
  );
  const from = iso(start);
  const to = iso(new Date(start.getTime() + (WEEKS * 7 - 1) * DAY_MS));
  const days = useQuery({
    queryKey: ['org', organization.slug, 'calendar', 'days', from, to],
    queryFn: () =>
      api<{ days: CalendarDay[] }>(
        orgPath(organization.slug, `/calendar/days?from=${from}&to=${to}`),
      ).then((data) => data.days),
    staleTime: 60 * 60 * 1000,
  });

  function reasonName(reason: NonWorkingReason | null): string {
    if (!reason) return '';
    if (reason.kind === 'weekend') return t('followUps.picker.weekend');
    if (reason.kind === 'org') return reason.label ?? t('followUps.picker.closed');
    const key = HOLIDAY_LABEL_KEYS[reason.key as HolidayKey];
    return key ? t(key) : t('followUps.picker.closed');
  }

  if (asking) {
    return (
      <div className="follow-ups__confirm" role="alertdialog" aria-label={asking.date}>
        <p>{t('followUps.picker.dayOff', { reason: reasonName(asking.reason) })}</p>
        <button type="button" className="button" onClick={() => onPick(asking.date, true)}>
          {t('followUps.picker.pickAnyway')}
        </button>
        <button type="button" className="button" onClick={() => setAsking(null)}>
          {t('followUps.cancel')}
        </button>
      </div>
    );
  }

  const weeks: CalendarDay[][] = [];
  for (let index = 0; index < (days.data?.length ?? 0); index += 7) {
    weeks.push((days.data ?? []).slice(index, index + 7));
  }
  return (
    <div className="follow-ups__picker">
      <div className="follow-ups__picker-nav">
        <button
          type="button"
          className="button"
          disabled={page === 0}
          onClick={() => setPage((value) => value - 1)}
        >
          {t('followUps.picker.earlier')}
        </button>
        <button
          type="button"
          className="button"
          disabled={page >= 8}
          onClick={() => setPage((value) => value + 1)}
        >
          {t('followUps.picker.later')}
        </button>
      </div>
      {days.isPending && <p role="status">{t('followUps.picker.loading')}</p>}
      <table className="follow-ups__picker-grid">
        <caption className="follow-ups__picker-caption">{monthsOf(from, to)}</caption>
        <thead>
          <tr>
            {Array.from({ length: 7 }, (_, index) => {
              const day = new Date(start.getTime() + index * DAY_MS);
              return (
                <th key={index} scope="col">
                  {WEEKDAY().format(day).replace(/\./g, '')}
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {weeks.map((week) => (
            <tr key={week[0]?.date}>
              {week.map((day) => (
                <td key={day.date}>
                  <button
                    type="button"
                    className={
                      day.is_working ? 'follow-ups__day' : 'follow-ups__day follow-ups__day--off'
                    }
                    disabled={day.date < today}
                    title={day.is_working ? undefined : reasonName(day.reason)}
                    aria-label={
                      day.is_working
                        ? shortDay(day.date)
                        : t('followUps.picker.dayOffLabel', {
                            date: shortDay(day.date),
                            reason: reasonName(day.reason),
                          })
                    }
                    onClick={() => (day.is_working ? onPick(day.date, false) : setAsking(day))}
                  >
                    {Number(day.date.slice(8))}
                  </button>
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
