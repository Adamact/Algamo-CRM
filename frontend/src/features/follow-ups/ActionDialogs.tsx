import { useQuery } from '@tanstack/react-query';
import { type ReactNode, useId, useMemo, useState, useRef } from 'react';
import { useTranslation } from 'react-i18next';

import {
  createReminder,
  type FollowUp,
  type FollowUpAction,
  OUTREACH_CHANNELS,
  type OutreachChannel,
  type SnoozePreset,
} from '@/api/followUps';
import { useSnoozeDates } from '@/api/calendar';
import { useAssignableMembers } from '@/api/members';
import { fetchFollowUpSettings, followUpSettingsKey } from '@/api/workSettings';
import { ApiError } from '@/lib/api';
import { formatShortDate } from '@/lib/dates';
import { errorMessage } from '@/lib/errors';
import { useOrg } from '@/org/useOrg';
import { useFocusTrap } from '@/lib/useFocusTrap';

import { CHANNEL_KEYS } from './LogDialogs';
import { useFollowUpMutations } from './useFollowUpMutations';
import { WorkingDayPicker } from './WorkingDayPicker';

import '@/components/records/records.css';
import './follow-ups.css';

interface DialogProps {
  followUp: FollowUp;
  /** Who the follow-up is about, for the dialog texts. */
  name: string;
  onClose: () => void;
}

/**
 * The single-row action (`followUp`), or the bulk bar's (#90): `onSubmit` receives the
 * same form values and does the request itself; `title` replaces the dialog title.
 */
type SharedDialogProps =
  | (DialogProps & { onSubmit?: undefined; title?: undefined })
  | {
      followUp?: undefined;
      onSubmit: (body: Record<string, unknown>) => Promise<unknown>;
      title: string;
      onClose: () => void;
    };

function useDialogAction(props: SharedDialogProps, action: FollowUpAction) {
  const { run } = useFollowUpMutations();
  return (body: Record<string, unknown>) =>
    props.onSubmit ? props.onSubmit(body) : run(props.followUp, action, body);
}

function useOrgToday(): string {
  const { organization } = useOrg();
  return useMemo(
    () => new Intl.DateTimeFormat('sv-SE', { timeZone: organization.time_zone }).format(new Date()),
    [organization.time_zone],
  );
}

function Frame({
  title,
  onClose,
  children,
}: {
  title: string;
  onClose: () => void;
  children: ReactNode;
}) {
  const titleId = useId();
  const dialogPanel = useRef<HTMLDivElement>(null);
  // Focus inside, Tab kept in, Escape closes, focus back on close (#286).
  useFocusTrap(dialogPanel, true, onClose);
  return (
    <div className="dialog-backdrop">
      <div
        ref={dialogPanel}
        className="dialog follow-ups__dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
      >
        <h2 id={titleId}>{title}</h2>
        {children}
      </div>
    </div>
  );
}

/** Runs an action, closes on success or conflict, shows anything else in the dialog. */
function useSubmit(onClose: () => void) {
  const { t } = useTranslation();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function submit(work: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await work();
      onClose();
    } catch (caught) {
      setError(caught instanceof ApiError ? errorMessage(caught) : t('followUps.actions.failed'));
    } finally {
      setBusy(false);
    }
  }
  return { busy, error, submit };
}

/**
 * The one day the presets count from for these due dates: today for an overdue or
 * due-today follow-up, its due date for an upcoming one (#349). `null` when the rows count
 * from different days, so no single date can be shown.
 */
export function snoozeBase(today: string, dueDates: readonly string[]): string | null {
  const bases = new Set(dueDates.map((due) => (due > today ? due : today)));
  if (bases.size === 0) return today;
  return bases.size === 1 ? [...bases][0]! : null;
}

/**
 * **Snooza** (key `s`): Imorgon, Om 2 arbetsdagar, Nästa vecka, or a picked date. Each
 * preset shows the date it leads to; an upcoming follow-up counts from its due date, so a
 * preset never moves it earlier (#349). The bulk bar passes the selected rows' `dueDates`.
 */
export function SnoozeDialog(props: SharedDialogProps & { dueDates?: readonly string[] }) {
  const { onClose } = props;
  const { t, i18n } = useTranslation();
  const perform = useDialogAction(props, 'snooze');
  const { busy, error, submit } = useSubmit(onClose);
  const today = useOrgToday();
  const [picking, setPicking] = useState(false);
  const base = snoozeBase(
    today,
    props.followUp ? [props.followUp.due_date] : (props.dueDates ?? []),
  );
  const dates = useSnoozeDates(base).data;
  const locale = i18n.language === 'en' ? 'en' : 'sv';
  const presets: [SnoozePreset, string][] = [
    ['tomorrow', t('followUps.snooze.tomorrow')],
    ['two_working_days', t('followUps.snooze.twoDays')],
    ['next_week', t('followUps.snooze.nextWeek')],
  ];
  return (
    <Frame title={props.title ?? t('followUps.snooze.title')} onClose={onClose}>
      {picking ? (
        <WorkingDayPicker
          today={today}
          onPick={(date, confirmed) =>
            void submit(() => perform({ date, confirm_non_working: confirmed }))
          }
        />
      ) : (
        <div className="follow-ups__choices">
          {presets.map(([preset, label]) => (
            <button
              key={preset}
              type="button"
              className="button"
              disabled={busy}
              onClick={() => void submit(() => perform({ preset }))}
            >
              {label}
              {dates && (
                <>
                  {/* The space stays outside the span, or the button's name loses it. */}{' '}
                  <span className="follow-ups__choice-date">
                    {formatShortDate(dates[preset], locale)}
                  </span>
                </>
              )}
            </button>
          ))}
          <button type="button" className="button" onClick={() => setPicking(true)}>
            {t('followUps.snooze.pickDate')}
          </button>
        </div>
      )}
      {!picking && base === null && (
        <p className="follow-ups__hint">{t('followUps.snooze.fromDueDate')}</p>
      )}
      {error && (
        <p className="follow-ups__error" role="alert">
          {error}
        </p>
      )}
      <div className="dialog__actions">
        <button type="button" className="button" onClick={onClose}>
          {t('followUps.cancel')}
        </button>
      </div>
    </Frame>
  );
}

/** **Hoppa över**: this attempt only, or the rest of the sequence, with an optional reason. */
export function SkipDialog({ followUp, name, onClose }: DialogProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const { run } = useFollowUpMutations();
  const { busy, error, submit } = useSubmit(onClose);
  const [mode, setMode] = useState<'next_attempt' | 'end_sequence'>('next_attempt');
  const [reason, setReason] = useState('');
  const group = useId();
  const reasonId = useId();
  // The wait between follow-ups, for the first option's text; fine without it.
  const settings = useQuery({
    queryKey: followUpSettingsKey(organization.slug),
    queryFn: () => fetchFollowUpSettings(organization.slug),
    retry: false,
    staleTime: 5 * 60 * 1000,
  });
  const days = settings.data?.next_wait_working_days;
  return (
    <Frame title={t('followUps.skip.title')} onClose={onClose}>
      <label>
        <input
          type="radio"
          name={group}
          checked={mode === 'next_attempt'}
          onChange={() => setMode('next_attempt')}
        />{' '}
        {days
          ? t('followUps.skip.nextAttemptIn', { count: days })
          : t('followUps.skip.nextAttempt')}
      </label>
      <label>
        <input
          type="radio"
          name={group}
          checked={mode === 'end_sequence'}
          onChange={() => setMode('end_sequence')}
        />{' '}
        {t('followUps.skip.endSequence', { name })}
      </label>
      <label htmlFor={reasonId}>{t('followUps.skip.reason')}</label>
      <input
        id={reasonId}
        value={reason}
        maxLength={500}
        onChange={(event) => setReason(event.target.value)}
      />
      {error && (
        <p className="follow-ups__error" role="alert">
          {error}
        </p>
      )}
      <div className="dialog__actions">
        <button type="button" className="button" onClick={onClose}>
          {t('followUps.cancel')}
        </button>
        <button
          type="button"
          className="button button--primary"
          disabled={busy}
          onClick={() =>
            void submit(() => run(followUp, 'skip', { mode, reason: reason.trim() || null }))
          }
        >
          {t('followUps.skip.confirm')}
        </button>
      </div>
    </Frame>
  );
}

/** **Markera som klar** (key `d`) on an automatic follow-up: "Hur har du kontaktat dem?" */
export function CompleteDialog(props: SharedDialogProps) {
  const { onClose } = props;
  const { t } = useTranslation();
  const perform = useDialogAction(props, 'complete');
  const { busy, error, submit } = useSubmit(onClose);
  const [channel, setChannel] = useState<OutreachChannel>('phone');
  const [scheduleNext, setScheduleNext] = useState(true);
  const channelId = useId();
  return (
    <Frame title={props.title ?? t('followUps.complete.title')} onClose={onClose}>
      <label htmlFor={channelId}>{t('followUps.channel')}</label>
      <select
        id={channelId}
        value={channel}
        onChange={(event) => setChannel(event.target.value as OutreachChannel)}
      >
        {OUTREACH_CHANNELS.map((option) => (
          <option key={option} value={option}>
            {t(CHANNEL_KEYS[option])}
          </option>
        ))}
      </select>
      <label>
        <input
          type="checkbox"
          checked={scheduleNext}
          onChange={(event) => setScheduleNext(event.target.checked)}
        />{' '}
        {t('followUps.complete.scheduleNext')}
      </label>
      {error && (
        <p className="follow-ups__error" role="alert">
          {error}
        </p>
      )}
      <div className="dialog__actions">
        <button type="button" className="button" onClick={onClose}>
          {t('followUps.cancel')}
        </button>
        <button
          type="button"
          className="button button--primary"
          disabled={busy}
          onClick={() => void submit(() => perform({ channel, schedule_next: scheduleNext }))}
        >
          {t('followUps.complete.confirm')}
        </button>
      </div>
    </Frame>
  );
}

/** **Tilldela**: to another active member who can edit records. */
export function ReassignDialog(props: SharedDialogProps) {
  const { onClose } = props;
  const { t } = useTranslation();
  const perform = useDialogAction(props, 'reassign');
  const { busy, error, submit } = useSubmit(onClose);
  const selectId = useId();
  // Who can be Ansvarig: the server lists active members who can edit records.
  const members = useAssignableMembers();
  const currentOwner = props.followUp?.owner_user_id;
  const candidates = (members.data ?? []).filter((member) => member.id !== currentOwner);
  const [owner, setOwner] = useState('');
  return (
    <Frame title={props.title ?? t('followUps.reassign.title')} onClose={onClose}>
      <label htmlFor={selectId}>{t('followUps.reassign.to')}</label>
      <select id={selectId} value={owner} onChange={(event) => setOwner(event.target.value)}>
        <option value="">{t('followUps.reassign.choose')}</option>
        {candidates.map((member) => (
          <option key={member.id} value={member.id}>
            {member.name}
          </option>
        ))}
      </select>
      {error && (
        <p className="follow-ups__error" role="alert">
          {error}
        </p>
      )}
      <div className="dialog__actions">
        <button type="button" className="button" onClick={onClose}>
          {t('followUps.cancel')}
        </button>
        <button
          type="button"
          className="button button--primary"
          disabled={busy || !owner}
          onClick={() => void submit(() => perform({ owner_user_id: owner }))}
        >
          {t('followUps.reassign.confirm')}
        </button>
      </div>
    </Frame>
  );
}

/** **Ny påminnelse**: a manual follow-up on a contact and/or a deal. */
export function ReminderDialog({
  contactId,
  dealId,
  onClose,
}: {
  contactId?: string;
  dealId?: string;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const { announce, refresh } = useFollowUpMutations();
  const { busy, error, submit } = useSubmit(onClose);
  const today = useOrgToday();
  const [date, setDate] = useState('');
  const [note, setNote] = useState('');
  const dateId = useId();
  const noteId = useId();
  return (
    <Frame title={t('followUps.reminder.title')} onClose={onClose}>
      <label htmlFor={dateId}>{t('followUps.date')}</label>
      <input
        id={dateId}
        type="date"
        min={today}
        value={date}
        onChange={(event) => setDate(event.target.value)}
      />
      <label htmlFor={noteId}>{t('followUps.reminder.note')}</label>
      <textarea
        id={noteId}
        rows={3}
        maxLength={2000}
        value={note}
        onChange={(event) => setNote(event.target.value)}
      />
      {error && (
        <p className="follow-ups__error" role="alert">
          {error}
        </p>
      )}
      <div className="dialog__actions">
        <button type="button" className="button" onClick={onClose}>
          {t('followUps.cancel')}
        </button>
        <button
          type="button"
          className="button button--primary"
          disabled={busy || !date}
          onClick={() =>
            void submit(async () => {
              const result = await createReminder(organization.slug, {
                contact_id: contactId,
                deal_id: dealId,
                due_date: date,
                note: note.trim() || undefined,
              });
              announce(t('followUps.actions.reminderCreated'), result);
              await refresh();
            })
          }
        >
          {t('followUps.save')}
        </button>
      </div>
    </Frame>
  );
}
