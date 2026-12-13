import { useQuery } from '@tanstack/react-query';

import { api } from '@/lib/api';
import { orgPath, useOrg } from '@/org/useOrg';

/** Why a day is not a working day: a weekend, a Swedish holiday or afton (`key`), or a day
 * the organization has closed itself (`label`). */
export interface NonWorkingReason {
  kind: 'weekend' | 'holiday' | 'afton' | 'org';
  key: string | null;
  label: string | null;
}

export interface CalendarDay {
  date: string;
  is_working: boolean;
  reason: NonWorkingReason | null;
}

/** One day of the organization's working-day calendar (#86); `date` is YYYY-MM-DD. */
export function useCalendarDay(date: string | null) {
  const { organization } = useOrg();
  return useQuery({
    queryKey: ['org', organization.slug, 'calendar', 'day', date],
    queryFn: () =>
      api<{ days: CalendarDay[] }>(
        orgPath(organization.slug, `/calendar/days?from=${date}&to=${date}`),
      ),
    enabled: date !== null && /^\d{4}-\d{2}-\d{2}$/.test(date),
    staleTime: 60 * 60 * 1000,
    select: (data) => data.days[0] ?? null,
  });
}

/** Where each snooze preset leads (#349), YYYY-MM-DD. */
export type SnoozeDates = Record<'tomorrow' | 'two_working_days' | 'next_week', string>;

/**
 * The dates the snooze presets give a follow-up due `due` (YYYY-MM-DD): counted from today
 * when it is overdue or due today, from `due` when it is upcoming. `null` skips the request.
 */
export function useSnoozeDates(due: string | null) {
  const { organization } = useOrg();
  return useQuery({
    queryKey: ['org', organization.slug, 'calendar', 'snooze-dates', due],
    queryFn: () =>
      api<SnoozeDates>(orgPath(organization.slug, `/calendar/snooze-dates?due=${due}`)),
    enabled: due !== null && /^\d{4}-\d{2}-\d{2}$/.test(due),
    staleTime: 5 * 60 * 1000,
    retry: false,
  });
}
