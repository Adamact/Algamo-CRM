import { useTranslation } from 'react-i18next';

import type { TimelineRendererProps } from '@/components/timeline/renderers';
import { TimelineRow } from '@/components/timeline/TimelineItem';
import { intlLocale } from '@/i18n/locale';

import { type Meeting, meetingTime } from './api';
import './meetings.css';

/** "Möte: {ämne}", "Möte" without a shared subject, "Inställt möte" when cancelled. */
export function useMeetingTitle(meeting: Pick<Meeting, 'subject' | 'is_cancelled'>): string {
  const { t } = useTranslation();
  const subject = meeting.subject;
  if (meeting.is_cancelled) {
    return subject ? t('meetings.cancelled', { subject }) : t('meetings.cancelledNoSubject');
  }
  return subject ? t('meetings.meeting', { subject }) : t('meetings.meetingNoSubject');
}

export function MeetingFacts({ meeting, timeZone }: { meeting: Meeting; timeZone: string }) {
  const { t } = useTranslation();
  const names = meeting.members.map((m) => m.name).filter(Boolean);
  return (
    <p className="meeting-item__facts">
      <span>{meetingTime(meeting, intlLocale(), timeZone, t('meetings.allDay'))}</span>
      {meeting.is_online_meeting && <span>{t('meetings.online')}</span>}
      {meeting.recurring && <span>{t('meetings.recurring')}</span>}
      {names.length > 0 && <span>{t('meetings.with', { names: names.join(', ') })}</span>}
    </p>
  );
}

/** Timeline kind `meeting` (#127): a synced calendar meeting with the record's contacts. */
export function MeetingTimelineItem({ item, context }: TimelineRendererProps) {
  const meeting = item.payload as unknown as Meeting;
  const title = useMeetingTitle(meeting);
  return (
    <TimelineRow
      item={item}
      context={context}
      sentence={title}
      details={<MeetingFacts meeting={meeting} timeZone={context.timeZone} />}
    />
  );
}
