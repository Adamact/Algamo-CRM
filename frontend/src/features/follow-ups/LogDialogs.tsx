import { type FormEvent, useId, useMemo, useState, useRef } from 'react';
import { useTranslation } from 'react-i18next';

import {
  logDealOutreach,
  logOutreach,
  logReply,
  OUTREACH_CHANNELS,
  type OutreachChannel,
  useRefreshFollowUps,
  voidOutreachEvent,
} from '@/api/followUps';
import { useFocusTrap } from '@/lib/useFocusTrap';
import type { RecordEntity } from '@/api/patchRecord';
import type { RecordRow } from '@/api/records';
import { rowName } from '@/components/record-table/cells';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { formatDate } from '@/lib/format';
import { useOrg } from '@/org/useOrg';

import './follow-ups.css';

export const CHANNEL_KEYS = {
  email: 'followUps.channels.email',
  phone: 'followUps.channels.phone',
  linkedin: 'followUps.channels.linkedin',
  other: 'followUps.channels.other',
} as const;

type Linked = { id: string; name: string | null; deleted: boolean } | null;

/** Today as YYYY-MM-DD in the organization's time zone. */
function useOrgToday(): string {
  const { organization } = useOrg();
  return useMemo(
    () => new Intl.DateTimeFormat('sv-SE', { timeZone: organization.time_zone }).format(new Date()),
    [organization.time_zone],
  );
}

function ChannelSelect({
  id,
  value,
  onChange,
}: {
  id: string;
  value: OutreachChannel;
  onChange: (channel: OutreachChannel) => void;
}) {
  const { t } = useTranslation();
  return (
    <select
      id={id}
      value={value}
      onChange={(event) => onChange(event.target.value as OutreachChannel)}
    >
      {OUTREACH_CHANNELS.map((channel) => (
        <option key={channel} value={channel}>
          {t(CHANNEL_KEYS[channel])}
        </option>
      ))}
    </select>
  );
}

/**
 * "Logga utskick" and "Logga svar" (#88): what the member did themselves, by phone, on
 * LinkedIn or from a mailbox the CRM does not see. Nothing is sent from here. On a deal
 * the contact is the deal's contact person; without one the outreach cannot be logged.
 */
export function LogOutreachDialog({
  mode,
  entity,
  record,
  onClose,
}: {
  mode: 'outreach' | 'reply';
  entity: RecordEntity;
  record: RecordRow;
  onClose: () => void;
}) {
  const dialogPanel = useRef<HTMLFormElement>(null);
  // Focus inside, Tab kept in, Esc closes (#286).
  useFocusTrap(dialogPanel, true, onClose);
  const { t } = useTranslation();
  const { organization } = useOrg();
  const refresh = useRefreshFollowUps();
  const today = useOrgToday();
  const titleId = useId();
  const dateId = useId();
  const channelId = useId();
  const subjectId = useId();
  const [date, setDate] = useState(today);
  const [channel, setChannel] = useState<OutreachChannel>(mode === 'reply' ? 'email' : 'phone');
  const [subject, setSubject] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [scheduled, setScheduled] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const contact = entity === 'deal' ? ((record.primary_contact as Linked) ?? null) : null;
  const personId =
    entity === 'deal' ? (contact && !contact.deleted ? contact.id : null) : record.id;
  const title = mode === 'reply' ? t('followUps.logReply') : t('followUps.logOutreach');

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!personId) return;
    if (date > today) {
      setError(t('followUps.futureDate'));
      return;
    }
    setBusy(true);
    setError(null);
    const day = date === today ? undefined : date;
    try {
      const result =
        mode === 'reply'
          ? await logReply(organization.slug, personId, {
              date: day,
              channel,
              deal_id: entity === 'deal' ? record.id : undefined,
            })
          : entity === 'deal'
            ? await logDealOutreach(organization.slug, record.id, {
                date: day,
                channel,
                contact_id: personId,
                subject: subject.trim() || undefined,
              })
            : await logOutreach(organization.slug, personId, {
                date: day,
                channel,
                subject: subject.trim() || undefined,
              });
      await refresh();
      if (result.follow_up && mode === 'outreach') {
        setScheduled(
          result.follow_up.kind === 'final_review'
            ? t('followUps.finalReviewScheduled', { date: formatDate(result.follow_up.due_date) })
            : t('followUps.followUpScheduled', {
                attempt: result.follow_up.attempt_number ?? 1,
                date: formatDate(result.follow_up.due_date),
              }),
        );
      } else {
        onClose();
      }
    } catch (caught) {
      setError(
        caught instanceof ApiError && caught.code === 'invalid_field'
          ? t('followUps.futureDate')
          : caught instanceof ApiError
            ? errorMessage(caught)
            : t('errors.generic'),
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="dialog-backdrop">
      <form
        ref={dialogPanel}
        className="dialog follow-ups__dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        onSubmit={(event) => void submit(event)}
      >
        <h2 id={titleId} className="company-dialog__title">
          {title}
        </h2>
        {scheduled ? (
          <>
            <p role="status">{scheduled}</p>
            <div className="dialog__actions">
              <button type="button" className="button button--primary" onClick={onClose}>
                {t('followUps.close')}
              </button>
            </div>
          </>
        ) : !personId ? (
          <>
            <p role="alert">{t('followUps.dealWithoutContact')}</p>
            <div className="dialog__actions">
              <button type="button" className="button" onClick={onClose}>
                {t('followUps.close')}
              </button>
            </div>
          </>
        ) : (
          <>
            <p className="record-page__muted">
              {entity === 'deal'
                ? t('followUps.toContactOnDeal', {
                    contact: contact?.name ?? '',
                    deal: rowName(record),
                  })
                : t('followUps.toContact', { contact: rowName(record) })}
            </p>
            <label htmlFor={dateId}>{t('followUps.date')}</label>
            <input
              id={dateId}
              type="date"
              max={today}
              value={date}
              required
              onChange={(event) => setDate(event.target.value)}
            />
            <label htmlFor={channelId}>{t('followUps.channel')}</label>
            <ChannelSelect id={channelId} value={channel} onChange={setChannel} />
            {mode === 'outreach' && (
              <>
                <label htmlFor={subjectId}>{t('followUps.subject')}</label>
                <input
                  id={subjectId}
                  value={subject}
                  maxLength={200}
                  onChange={(event) => setSubject(event.target.value)}
                />
              </>
            )}
            {error && (
              <p role="alert" className="follow-ups__error">
                {error}
              </p>
            )}
            <div className="dialog__actions">
              <button type="button" className="button" onClick={onClose}>
                {t('followUps.cancel')}
              </button>
              <button type="submit" className="button button--primary" disabled={busy || !date}>
                {t('followUps.save')}
              </button>
            </div>
          </>
        )}
      </form>
    </div>
  );
}

/** "Makulera" (#88): undo a manual entry, with a reason that stays on the timeline. */
export function VoidEventDialog({
  eventId,
  isReply,
  onClose,
}: {
  eventId: string;
  isReply: boolean;
  onClose: () => void;
}) {
  const dialogPanel = useRef<HTMLFormElement>(null);
  // Focus inside, Tab kept in, Esc closes (#286).
  useFocusTrap(dialogPanel, true, onClose);
  const { t } = useTranslation();
  const { organization } = useOrg();
  const refresh = useRefreshFollowUps();
  const titleId = useId();
  const reasonId = useId();
  const [reason, setReason] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!reason.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await voidOutreachEvent(organization.slug, eventId, reason.trim());
      await refresh();
      onClose();
    } catch (caught) {
      setError(
        caught instanceof ApiError && caught.status === 403
          ? t('followUps.voidForbidden')
          : caught instanceof ApiError
            ? errorMessage(caught)
            : t('errors.generic'),
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="dialog-backdrop">
      <form
        ref={dialogPanel}
        className="dialog follow-ups__dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        onSubmit={(event) => void submit(event)}
      >
        <h2 id={titleId} className="company-dialog__title">
          {t('followUps.voidTitle')}
        </h2>
        {isReply && <p className="record-page__muted">{t('followUps.voidReplyHint')}</p>}
        <label htmlFor={reasonId}>{t('followUps.voidReason')}</label>
        <input
          id={reasonId}
          value={reason}
          maxLength={500}
          autoFocus
          onChange={(event) => setReason(event.target.value)}
        />
        {error && (
          <p role="alert" className="follow-ups__error">
            {error}
          </p>
        )}
        <div className="dialog__actions">
          <button type="button" className="button" onClick={onClose}>
            {t('followUps.cancel')}
          </button>
          <button
            type="submit"
            className="button button--primary"
            disabled={busy || !reason.trim()}
          >
            {t('followUps.void')}
          </button>
        </div>
      </form>
    </div>
  );
}
