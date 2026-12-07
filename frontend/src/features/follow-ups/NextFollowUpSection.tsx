import { useQuery } from '@tanstack/react-query';
import { useId, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import type { CalendarDay } from '@/api/calendar';
import {
  createReminder,
  fetchFollowUps,
  type FollowUp,
  followUpAction,
  type FollowUpActionResult,
  followUpsKey,
} from '@/api/followUps';
import { fetchAssignable } from '@/api/members';
import type { RecordRow } from '@/api/records';
import { api } from '@/lib/api';
import { useSession } from '@/lib/session';
import { orgPath, useOrg } from '@/org/useOrg';

import { shortDay, useFollowUpMutations } from './useFollowUpMutations';
import './follow-ups.css';

const DAY_MS = 24 * 60 * 60 * 1000;
/** Enough calendar for "+1 månad" and the first working day after it. */
const CHIP_WINDOW_DAYS = 45;

function addDays(isoDate: string, days: number): string {
  return new Date(Date.parse(`${isoDate}T00:00:00Z`) + days * DAY_MS).toISOString().slice(0, 10);
}

/** The same day next month, or the month's last day (31 jan → 28 feb). */
function addMonth(isoDate: string): string {
  const [year = 1970, month = 1, day = 1] = isoDate.split('-').map(Number);
  const last = new Date(Date.UTC(year, month + 1, 0)).getUTCDate();
  return new Date(Date.UTC(year, month, Math.min(day, last))).toISOString().slice(0, 10);
}

/** The first working day on or after `isoDate`; the date itself without a calendar. */
function workingOnOrAfter(days: CalendarDay[], isoDate: string): string {
  return days.find((day) => day.date >= isoDate && day.is_working)?.date ?? isoDate;
}

/** "+2 arbetsdagar", "+1 vecka", "+1 månad", snapped to the org's working days (#86). */
export function chipDates(
  today: string,
  days: CalendarDay[],
): { twoWorkingDays: string; week: string; month: string } {
  const working = days.filter((day) => day.date > today && day.is_working);
  return {
    twoWorkingDays: working[1]?.date ?? addDays(today, 2),
    week: workingOnOrAfter(days, addDays(today, 7)),
    month: workingOnOrAfter(days, addMonth(today)),
  };
}

function useOrgToday(): string {
  const { organization } = useOrg();
  return useMemo(
    () => new Intl.DateTimeFormat('sv-SE', { timeZone: organization.time_zone }).format(new Date()),
    [organization.time_zone],
  );
}

// "+2 arbetsdagar", "+1 vecka", "+1 månad".
const CHIPS = [
  ['twoWorkingDays', 'followUps.next.chips.twoWorkingDays'],
  ['week', 'followUps.next.chips.week'],
  ['month', 'followUps.next.chips.month'],
] as const;

type Asking = { kind: 'move'; date: string } | { kind: 'clear' } | null;

interface NextFollowUpSectionProps {
  entity: 'person' | 'deal';
  record: RecordRow;
  readOnly: boolean;
}

/**
 * **Uppföljning** on a contact or a deal (#93): Nästa uppföljning, Ansvarig and Vad ska
 * följas upp?. Setting a date is a manual follow-up (#91); with an open automatic one the
 * member chooses to move it or add a separate reminder. Clearing removes a manual
 * reminder; an automatic follow-up is handled in Följ upp idag.
 */
export function NextFollowUpSection({ entity, record, readOnly }: NextFollowUpSectionProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const slug = organization.slug;
  const session = useSession();
  const today = useOrgToday();
  const { announce, refresh } = useFollowUpMutations();
  const ids = useId();
  const filter = entity === 'deal' ? { dealId: record.id } : { contactId: record.id };
  // The same cache as the Uppföljning tab (#91).
  const followUps = useQuery({
    queryKey: [...followUpsKey(slug), entity, record.id],
    queryFn: () => fetchFollowUps(slug, filter),
  });
  const [editing, setEditing] = useState(false);
  const [asking, setAsking] = useState<Asking>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const open = followUps.data ?? [];
  const first: FollowUp | null = open[0] ?? null;
  const next = (record.next_follow_up_date as string | null | undefined) ?? first?.due_date ?? null;
  const automatic = first !== null && first.kind !== 'manual';
  const title = (followUp: FollowUp) =>
    followUp.kind === 'final_review'
      ? t('followUps.tab.finalReview')
      : t('followUps.tab.attempt', { attempt: followUp.attempt_number ?? 1 });

  const recordOwner = (record.owner_user_id as string | null | undefined) ?? null;
  const [date, setDate] = useState('');
  const [owner, setOwner] = useState('');
  const [note, setNote] = useState('');

  const members = useQuery({
    queryKey: ['org', slug, 'members', 'assignable'],
    queryFn: () => fetchAssignable(slug).then((data) => data.members),
    enabled: editing,
  });
  const calendar = useQuery({
    queryKey: ['org', slug, 'calendar', 'days', today, CHIP_WINDOW_DAYS],
    queryFn: () =>
      api<{ days: CalendarDay[] }>(
        orgPath(slug, `/calendar/days?from=${today}&to=${addDays(today, CHIP_WINDOW_DAYS)}`),
      ).then((data) => data.days),
    enabled: editing,
    staleTime: 60 * 60 * 1000,
  });
  const chips = chipDates(today, calendar.data ?? []);

  function startEditing() {
    setDate(next ?? '');
    // Ansvarig: the follow-up's, else the record owner, else the member themselves.
    setOwner(first?.owner_user_id ?? recordOwner ?? session.data?.user.id ?? '');
    setNote(first && !automatic ? (first.note ?? '') : '');
    setError(null);
    setEditing(true);
  }

  async function perform(work: () => Promise<FollowUpActionResult | null>, message: string) {
    setBusy(true);
    setError(null);
    try {
      const result = await work();
      if (result) announce(message, result);
      await refresh();
      setEditing(false);
      setAsking(null);
    } catch {
      setError(t('followUps.next.failed'));
    } finally {
      setBusy(false);
    }
  }

  const target = entity === 'deal' ? { deal_id: record.id } : { contact_id: record.id };

  function createSeparate(day: string) {
    return perform(
      () =>
        createReminder(slug, {
          ...target,
          due_date: day,
          owner_user_id: owner || undefined,
          note: note.trim() || undefined,
        }),
      t('followUps.next.saved', { date: shortDay(day) }),
    );
  }

  function move(followUp: FollowUp, day: string) {
    return perform(
      () => followUpAction(slug, followUp, 'snooze', { date: day, confirm_non_working: true }),
      t('followUps.next.saved', { date: shortDay(day) }),
    );
  }

  /** A manual reminder: its date, then its owner and its note, each only if changed. */
  function updateManual(followUp: FollowUp, day: string) {
    return perform(
      async () => {
        let current = followUp;
        let last: FollowUpActionResult | null = null;
        if (day !== current.due_date) {
          last = await followUpAction(slug, current, 'snooze', {
            date: day,
            confirm_non_working: true,
          });
          current = last.follow_up;
        }
        if (owner && owner !== current.owner_user_id) {
          last = await followUpAction(slug, current, 'reassign', { owner_user_id: owner });
          current = last.follow_up;
        }
        if ((note.trim() || null) !== (current.note ?? null)) {
          await api(orgPath(slug, `/follow-ups/${encodeURIComponent(current.id)}`), {
            method: 'PATCH',
            json: { note: note.trim() || null, expected_updated_at: current.updated_at },
          });
        }
        return last;
      },
      t('followUps.next.saved', { date: shortDay(day) }),
    );
  }

  function save() {
    if (!date) return;
    if (first === null) return void createSeparate(date);
    if (automatic) return setAsking({ kind: 'move', date });
    return void updateManual(first, date);
  }

  function clear() {
    if (!first || automatic) return;
    void perform(() => followUpAction(slug, first, 'cancel'), t('followUps.next.cleared'));
  }

  const memberName = (id: string | null | undefined) =>
    (members.data ?? []).find((member) => member.id === id)?.name ?? null;

  return (
    <section className="record-page__group follow-ups__next" aria-label={t('followUps.next.title')}>
      <h2>{t('followUps.next.title')}</h2>
      <dl>
        <div className="record-page__field">
          <dt>{t('followUps.next.date')}</dt>
          <dd>
            {next ? (
              <span>{shortDay(next)}</span>
            ) : (
              <span className="field-value--empty">{t('followUps.next.none')}</span>
            )}
            {first && automatic && (
              <span className="follow-ups__next-kind">
                {' '}
                {t('followUps.next.automatic', { title: title(first) })}
              </span>
            )}
          </dd>
        </div>
        {first && !automatic && first.note && (
          <div className="record-page__field">
            <dt>{t('followUps.next.note')}</dt>
            <dd>{first.note}</dd>
          </div>
        )}
      </dl>
      {!readOnly && !editing && (
        <button type="button" className="button button--link" onClick={startEditing}>
          {next ? t('followUps.next.change') : t('followUps.next.set')}
        </button>
      )}
      {automatic && (
        <Link className="follow-ups__next-queue" to={orgPath(slug, '/uppfoljning')}>
          {t('followUps.next.manageInQueue')}
        </Link>
      )}
      {editing && (
        <div className="follow-ups__next-form">
          <label htmlFor={`${ids}-date`}>{t('followUps.next.date')}</label>
          <input
            id={`${ids}-date`}
            type="date"
            min={today}
            value={date}
            onChange={(event) => setDate(event.target.value)}
          />
          <div
            role="group"
            aria-label={t('followUps.next.chipsLabel')}
            className="follow-ups__chips"
          >
            {CHIPS.map(([key, label]) => (
              <button
                key={key}
                type="button"
                className="timeline-filters__chip"
                aria-pressed={date === chips[key]}
                disabled={calendar.isPending}
                onClick={() => setDate(chips[key])}
              >
                {t(label)}
              </button>
            ))}
          </div>
          <>
            <label htmlFor={`${ids}-owner`}>{t('followUps.next.owner')}</label>
            <select
              id={`${ids}-owner`}
              value={owner}
              onChange={(event) => setOwner(event.target.value)}
            >
              {owner && !memberName(owner) && <option value={owner}>{owner}</option>}
              {(members.data ?? []).map((member) => (
                <option key={member.id} value={member.id}>
                  {member.name}
                </option>
              ))}
            </select>
            <label htmlFor={`${ids}-note`}>{t('followUps.next.note')}</label>
            <textarea
              id={`${ids}-note`}
              rows={2}
              maxLength={2000}
              placeholder={t('followUps.next.notePlaceholder')}
              value={note}
              onChange={(event) => setNote(event.target.value)}
            />
          </>
          {error && (
            <p className="follow-ups__error" role="alert">
              {error}
            </p>
          )}
          <div className="dialog__actions">
            {first && !automatic && (
              <button
                type="button"
                className="button button--danger"
                disabled={busy}
                onClick={() => setAsking({ kind: 'clear' })}
              >
                {t('followUps.next.clear')}
              </button>
            )}
            <button type="button" className="button" onClick={() => setEditing(false)}>
              {t('followUps.next.cancel')}
            </button>
            <button
              type="button"
              className="button button--primary"
              disabled={busy || !date}
              onClick={save}
            >
              {t('followUps.next.save')}
            </button>
          </div>
        </div>
      )}
      {asking?.kind === 'move' && first && (
        <div
          className="follow-ups__confirm"
          role="alertdialog"
          aria-label={t('followUps.next.date')}
        >
          <p>
            {t('followUps.next.moveOrSeparate', {
              title: title(first),
              date: shortDay(first.due_date),
            })}
          </p>
          <button
            type="button"
            className="button button--primary"
            disabled={busy}
            onClick={() => void move(first, asking.date)}
          >
            {t('followUps.next.move')}
          </button>
          <button
            type="button"
            className="button"
            disabled={busy}
            onClick={() => void createSeparate(asking.date)}
          >
            {t('followUps.next.separate')}
          </button>
          <button type="button" className="button" onClick={() => setAsking(null)}>
            {t('followUps.next.cancel')}
          </button>
        </div>
      )}
      {asking?.kind === 'clear' && (
        <div
          className="follow-ups__confirm"
          role="alertdialog"
          aria-label={t('followUps.next.clearQuestion')}
        >
          <p>{t('followUps.next.clearQuestion')}</p>
          <button type="button" className="button button--danger" disabled={busy} onClick={clear}>
            {t('followUps.next.clearConfirm')}
          </button>
          <button type="button" className="button" onClick={() => setAsking(null)}>
            {t('followUps.next.cancel')}
          </button>
        </div>
      )}
    </section>
  );
}
