import { useTranslation } from 'react-i18next';

import { useOrg } from '@/org/useOrg';

import { type Meeting, type MeetingEntity, useUpcomingMeetings } from './api';
import { MeetingFacts, useMeetingTitle } from './MeetingTimelineItem';
import './meetings.css';

function UpcomingMeeting({ meeting, timeZone }: { meeting: Meeting; timeZone: string }) {
  const title = useMeetingTitle(meeting);
  return (
    <li className={meeting.is_cancelled ? 'meeting-item meeting-item--cancelled' : 'meeting-item'}>
      <p className="meeting-item__title">{title}</p>
      <MeetingFacts meeting={meeting} timeZone={timeZone} />
    </li>
  );
}

/**
 * "Kommande möten" (#127): the next five meetings with the record's contacts. Only shown
 * when there is one: organizations without a connected calendar see nothing.
 */
export function UpcomingMeetings({
  entity,
  recordId,
}: {
  entity: MeetingEntity;
  recordId: string;
}) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const meetings = useUpcomingMeetings(organization.slug, entity, recordId);
  if (!meetings.data?.length) return null;
  const title = t('meetings.upcoming.title');
  return (
    <section className="record-page__related meetings-upcoming" aria-label={title}>
      <h3>{title}</h3>
      <ul className="meetings-upcoming__list">
        {meetings.data.map((meeting) => (
          <UpcomingMeeting key={meeting.id} meeting={meeting} timeZone={organization.time_zone} />
        ))}
      </ul>
    </section>
  );
}
