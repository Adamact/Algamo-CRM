import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import { fetchFollowUps, type FollowUp, followUpsKey, type QueueDraftState } from '@/api/followUps';
import { rowName } from '@/components/record-table/cells';
import type { RecordTabProps } from '@/features/record-page/recordTabs';
import { Can } from '@/org/Can';
import { useOrg } from '@/org/useOrg';

import { ReminderDialog } from './ActionDialogs';
import { FollowUpActionMenu } from './FollowUpActionMenu';
import { shortDay } from './useFollowUpMutations';
import './follow-ups.css';

/**
 * **Uppföljning** on a contact or a deal (#91): the open follow-ups with their actions
 * (**Öppna utkast** included, #92), and **Ny påminnelse**. The queue across all records
 * is the Följ upp idag page (#90).
 */
export function FollowUpsTab({ entity, record }: RecordTabProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const [creating, setCreating] = useState(false);
  const filter = entity === 'deal' ? { dealId: record.id } : { contactId: record.id };
  const followUps = useQuery({
    queryKey: [...followUpsKey(organization.slug), entity, record.id],
    queryFn: () => fetchFollowUps(organization.slug, filter),
  });
  const name = rowName(record);
  const title = (followUp: FollowUp) =>
    followUp.kind === 'manual'
      ? t('followUps.tab.reminder')
      : followUp.kind === 'final_review'
        ? t('followUps.tab.finalReview')
        : t('followUps.tab.attempt', { attempt: followUp.attempt_number ?? 1 });
  const rows = followUps.data ?? [];
  // A contact marked Kontakta inte is known here; any other reason (no email address, a
  // deal without a contact person) the server answers when the button is pressed.
  const draft: QueueDraftState | undefined =
    entity === 'person' && record.do_not_contact === true
      ? { available: false, reason: 'do_not_contact' }
      : undefined;
  return (
    <section className="follow-ups__tab" aria-label={t('followUps.tab.title')}>
      {!record.deleted_at && (
        <Can permission="records.write">
          <button type="button" className="button" onClick={() => setCreating(true)}>
            {t('followUps.reminder.title')}
          </button>
        </Can>
      )}
      {followUps.isPending && <p role="status">{t('followUps.picker.loading')}</p>}
      {followUps.isSuccess && rows.length === 0 && <p>{t('followUps.tab.empty')}</p>}
      <ul className="follow-ups__list">
        {rows.map((followUp) => (
          <li key={followUp.id} className="follow-ups__row">
            <p className="follow-ups__row-title">
              {title(followUp)}{' '}
              <span className="follow-ups__due">
                {t('followUps.tab.due', { date: shortDay(followUp.due_date) })}
              </span>
              {followUp.last_signal && (
                <span className="follow-ups__signal">
                  {followUp.last_signal === 'bounce'
                    ? t('followUps.timeline.bounce')
                    : t('followUps.timeline.autoReply')}
                </span>
              )}
            </p>
            {followUp.note && <p className="follow-ups__note">{followUp.note}</p>}
            <FollowUpActionMenu followUp={followUp} name={name} draft={draft} />
          </li>
        ))}
      </ul>
      {creating && (
        <ReminderDialog
          contactId={entity === 'person' ? record.id : undefined}
          dealId={entity === 'deal' ? record.id : undefined}
          onClose={() => setCreating(false)}
        />
      )}
    </section>
  );
}
