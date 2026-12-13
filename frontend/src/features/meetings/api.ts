import { useQuery } from '@tanstack/react-query';

import type { CalendarShare, MailAccountCard } from '@/features/mail/api';
import { api } from '@/lib/api';
import { orgPath } from '@/org/useOrg';

/** A synced meeting on a record (#127): metadata only, never a body. */
export interface Meeting {
  id: string;
  /** Null when no member shares subjects ("Visa bara tid"). */
  subject: string | null;
  starts_at: string;
  ends_at: string;
  is_all_day: boolean;
  is_cancelled: boolean;
  is_online_meeting: boolean;
  recurring: boolean;
  members: { id: string; name: string | null }[];
}

export type MeetingEntity = 'person' | 'company' | 'deal';

export const upcomingMeetingsKey = (slug: string, entity: MeetingEntity, id: string) =>
  ['org', slug, 'meetings', entity, id] as const;

export function useUpcomingMeetings(slug: string, entity: MeetingEntity, id: string) {
  return useQuery({
    queryKey: upcomingMeetingsKey(slug, entity, id),
    queryFn: () => api<{ meetings: Meeting[] }>(orgPath(slug, `/records/${entity}/${id}/meetings`)),
    select: (data) => data.meetings,
  });
}

/** "Anslut kalender": full-page navigation to Microsoft for the calendar scope. */
export function calendarConnectUrl(slug: string): string {
  return `/api${orgPath(slug, '/mail/microsoft/connect')}?calendar=1`;
}

export function setCalendarShare(slug: string, share: CalendarShare): Promise<MailAccountCard> {
  return api(orgPath(slug, '/calendar/share'), { method: 'PUT', json: { share } });
}

export function disconnectCalendar(
  slug: string,
  keepMeetings: boolean,
): Promise<MailAccountCard & { removed: number }> {
  return api(orgPath(slug, '/calendar/disconnect'), {
    method: 'POST',
    json: { keep_meetings: keepMeetings },
  });
}

/** "14:00–15:00" or "Heldag", in the organization's time zone. */
export function meetingTime(
  meeting: Pick<Meeting, 'starts_at' | 'ends_at' | 'is_all_day'>,
  locale: string,
  timeZone: string,
  allDay: string,
): string {
  const day = new Intl.DateTimeFormat(locale, {
    weekday: 'short',
    day: 'numeric',
    month: 'short',
    timeZone,
  }).format(new Date(meeting.starts_at));
  if (meeting.is_all_day) return `${day}, ${allDay}`;
  const time = new Intl.DateTimeFormat(locale, { hour: '2-digit', minute: '2-digit', timeZone });
  return `${day} ${time.format(new Date(meeting.starts_at))}–${time.format(new Date(meeting.ends_at))}`;
}
