import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import {
  registerTimelineRenderer,
  type TimelineRendererProps,
} from '@/components/timeline/renderers';
import { registerTimelineChip } from '@/components/timeline/TimelineFilters';
import { actorName, TimelineRow } from '@/components/timeline/TimelineItem';
import {
  registerRecordHeaderAction,
  registerRecordTab,
  type RecordTabProps,
} from '@/features/record-page/recordTabs';
import i18n from '@/i18n';
import { systemLabel } from '@/lib/systemValues';
import { formatDate } from '@/lib/format';
import { useSession } from '@/lib/session';
import { Can } from '@/org/Can';
import { usePermission } from '@/org/usePermission';

import { FollowUpsTab } from './FollowUpsTab';
import { CHANNEL_KEYS, LogOutreachDialog, VoidEventDialog } from './LogDialogs';
import { shortDay } from './useFollowUpMutations';
import './follow-ups.css';

type Translate = (key: string, options?: Record<string, unknown>) => string;
const translate: Translate = (key, options) => (i18n.t as unknown as Translate)(key, options);

interface FollowUpPayload {
  event:
    | 'outreach_logged'
    | 'reply_logged'
    | 'auto_reply'
    | 'bounce'
    | 'voided'
    | 'scheduled'
    | 'next_date_set'
    | 'final_review'
    | 'closed'
    | 'snoozed'
    | 'reassigned'
    | 'reopened'
    | 'draft_opened';
  event_id?: string;
  channel?: keyof typeof CHANNEL_KEYS;
  subject?: string | null;
  voided?: boolean;
  voided_type?: string;
  reason?: string | null;
  kind?: string;
  attempt?: number | null;
  attempts?: number;
  due_date?: string;
  resolution?: string;
  to_name?: string | null;
  stage?: string | null;
  /** A system-defined stage (#134): named in the reader's language. */
  stage_system_key?: string | null;
  quote_valid_until?: string | null;
}

const CLOSED_KEYS: Record<string, string> = {
  replied: 'followUps.timeline.closedReplied',
  closed_no_reply: 'followUps.timeline.closedNoReply',
  manual_done: 'followUps.timeline.closedDone',
  skipped: 'followUps.timeline.closedSkipped',
  stage_reached: 'followUps.timeline.closedStage',
  do_not_contact: 'followUps.timeline.closedDoNotContact',
  cancelled_by_user: 'followUps.timeline.closedCancelled',
  quote_closed: 'followUps.timeline.closedQuote',
  meeting_booked: 'followUps.timeline.closedMeetingBooked',
};

/** The sentence of one entry. Manual entries say "loggat", never "skickat" (R1). */
function sentenceFor(payload: FollowUpPayload, name: string): string {
  const channel = payload.channel ? translate(CHANNEL_KEYS[payload.channel]) : '';
  switch (payload.event) {
    case 'outreach_logged':
      return translate('followUps.timeline.outreachLogged', { name, channel });
    case 'reply_logged':
      return translate('followUps.timeline.replyLogged', { name, channel });
    case 'auto_reply':
      return translate('followUps.timeline.autoReply');
    case 'bounce':
      return translate('followUps.timeline.bounce');
    case 'voided':
      return translate('followUps.timeline.voided', { name, reason: payload.reason ?? '' });
    case 'scheduled':
      if (payload.kind === 'quote_expiry') {
        return translate('followUps.timeline.quoteScheduled', {
          date: formatDate(payload.quote_valid_until ?? ''),
        });
      }
      return payload.kind === 'manual'
        ? translate('followUps.timeline.manualScheduled', {
            date: formatDate(payload.due_date ?? ''),
          })
        : translate('followUps.timeline.scheduled', {
            attempt: payload.attempt ?? 1,
            date: formatDate(payload.due_date ?? ''),
          });
    case 'next_date_set':
      // "Adam satte nästa uppföljning till fre 15 jan" (#93).
      return translate('followUps.timeline.nextDateSet', {
        name,
        date: shortDay(payload.due_date ?? ''),
      });
    case 'final_review':
      return translate('followUps.timeline.finalReview', { count: payload.attempts ?? 0 });
    case 'closed': {
      const closed =
        payload.resolution === 'stage_reached' && payload.stage
          ? translate('followUps.timeline.closedStageNamed', {
              stage: systemLabel(i18n.t, payload.stage_system_key, payload.stage),
            })
          : translate(
              CLOSED_KEYS[payload.resolution ?? ''] ?? 'followUps.timeline.closedCancelled',
            );
      return payload.reason
        ? translate('followUps.timeline.withReason', { sentence: closed, reason: payload.reason })
        : closed;
    }
    case 'snoozed':
      return translate('followUps.timeline.snoozed', {
        name,
        date: shortDay(payload.due_date ?? ''),
      });
    case 'reassigned':
      return translate('followUps.timeline.reassigned', { name, to: payload.to_name ?? '' });
    case 'reopened':
      return translate('followUps.timeline.reopened', { name });
    case 'draft_opened':
      // Öppna utkast (#92): prepared, never "skickade" until a send is seen or confirmed.
      return payload.attempt
        ? translate('followUps.timeline.draftOpened', { name, attempt: payload.attempt })
        : translate('followUps.timeline.draftOpenedReminder', { name });
  }
}

/**
 * Logged outreach and the follow-up lifecycle on a record's Historik (#88). A manual entry
 * can be undone ("Makulera") by whoever logged it or by an admin; an undone entry stays,
 * struck through, next to the entry that says who undid it and why.
 */
function FollowUpTimelineItem({ item, context }: TimelineRendererProps) {
  const { t } = useTranslation();
  const session = useSession();
  const canWrite = usePermission('records.write');
  const isAdmin = usePermission('members.manage');
  const [voiding, setVoiding] = useState(false);
  const payload = item.payload as unknown as FollowUpPayload;
  const logged = payload.event === 'outreach_logged' || payload.event === 'reply_logged';
  const mine = item.actor?.user_id != null && item.actor.user_id === session.data?.user.id;
  const mayVoid = logged && !payload.voided && canWrite && (mine || isAdmin);
  const sentence = sentenceFor(payload, actorName(item.actor));

  return (
    <TimelineRow
      item={item}
      context={context}
      sentence={payload.voided ? t('followUps.timeline.struck', { sentence }) : sentence}
      details={
        <>
          {payload.subject && (
            <p
              className={
                payload.voided ? 'follow-ups__subject follow-ups__voided' : 'follow-ups__subject'
              }
            >
              {payload.subject}
            </p>
          )}
          {mayVoid && payload.event_id && (
            <button type="button" className="timeline__link" onClick={() => setVoiding(true)}>
              {t('followUps.void')}
            </button>
          )}
          {voiding && payload.event_id && (
            <VoidEventDialog
              eventId={payload.event_id}
              isReply={payload.event === 'reply_logged'}
              onClose={() => setVoiding(false)}
            />
          )}
        </>
      }
    />
  );
}

/** "Logga utskick" and "Logga svar" in the header of contact and deal pages. */
function LogActions({ entity, record }: RecordTabProps) {
  const { t } = useTranslation();
  const [open, setOpen] = useState<'outreach' | 'reply' | null>(null);
  if (record.deleted_at) return null;
  return (
    <Can permission="records.write">
      <button type="button" className="button" onClick={() => setOpen('outreach')}>
        {t('followUps.logOutreach')}
      </button>{' '}
      <button type="button" className="button" onClick={() => setOpen('reply')}>
        {t('followUps.logReply')}
      </button>
      {open && (
        <LogOutreachDialog
          key={open}
          mode={open}
          entity={entity}
          record={record}
          onClose={() => setOpen(null)}
        />
      )}
    </Can>
  );
}

registerRecordHeaderAction({
  id: 'follow-up-log',
  entityTypes: ['person', 'deal'],
  render: (props) => <LogActions {...props} />,
});
// **Uppföljning** (#91): the open follow-ups of a contact or a deal, with their actions.
registerRecordTab({
  id: 'follow-ups',
  entityTypes: ['person', 'deal'],
  labelKey: 'followUps.tab.title',
  order: 15,
  component: FollowUpsTab,
});
registerTimelineRenderer('follow_up', FollowUpTimelineItem);
registerTimelineChip({
  id: 'follow-ups',
  labelKey: 'timeline.filters.followUps',
  kinds: ['follow_up'],
  order: 40,
});
