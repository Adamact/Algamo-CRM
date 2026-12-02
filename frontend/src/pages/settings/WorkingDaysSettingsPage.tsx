import { useQuery, useQueryClient } from '@tanstack/react-query';
import { RecomputePrompt } from '@/features/follow-ups/RecomputePrompt';
import { type FormEvent, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import {
  AFTON_KEYS,
  type AftonKey,
  type AftonRule,
  type CalendarSettings,
  calendarSettingsKey,
  createRange,
  deleteRange,
  fetchCalendarSettings,
  fetchHolidays,
  fetchRanges,
  type NonWorkingRange,
  type RangeInput,
  restoreRange,
  saveCalendarSettings,
  updateRange,
} from '@/api/workSettings';
import { PageHeader } from '@/components/shell/PageHeader';
import { RouteSkeleton } from '@/components/states/RouteSkeleton';
import { RecordTimeline } from '@/components/timeline/RecordTimeline';
import { ApiError } from '@/lib/api';
import { formatShortDate } from '@/lib/dates';
import { errorMessage } from '@/lib/errors';
import { HOLIDAY_LABEL_KEYS, type HolidayKey } from '@/lib/holidays';
import { useOrg } from '@/org/useOrg';
import { SettingsMeta, settingsErrorMessage } from '@/pages/settings/SettingsMeta';

import './work-settings.css';

const WEEKDAY_KEYS = {
  1: 'settings.workingDays.weekdays.1',
  2: 'settings.workingDays.weekdays.2',
  3: 'settings.workingDays.weekdays.3',
  4: 'settings.workingDays.weekdays.4',
  5: 'settings.workingDays.weekdays.5',
  6: 'settings.workingDays.weekdays.6',
  7: 'settings.workingDays.weekdays.7',
} as const;
const WEEKDAYS = [1, 2, 3, 4, 5, 6, 7] as const;
const MAX_RANGE_DAYS = 92;

/** Inställningar → Arbetsdagar (#86): admins edit, everyone else reads. */
export function WorkingDaysSettingsPage() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const [justSaved, setJustSaved] = useState(false);
  const settings = useQuery({
    queryKey: calendarSettingsKey(organization.slug),
    queryFn: () => fetchCalendarSettings(organization.slug),
  });

  return (
    <>
      <PageHeader title={t('settings.sections.workingDays')} />
      {settings.isPending ? (
        <RouteSkeleton />
      ) : settings.isError ? (
        <p role="alert">
          {settings.error instanceof ApiError ? errorMessage(settings.error) : t('errors.generic')}
        </p>
      ) : (
        <>
          <CalendarForm
            key={settings.data.updated_at ?? 'defaults'}
            initial={settings.data}
            justSaved={justSaved}
            onSavedChange={setJustSaved}
          />
          <RecomputePrompt saved={justSaved} />
          <HolidayList />
          <RangesSection canEdit={settings.data.can_edit} />
          <SettingsMeta
            settings={settings.data}
            renderHistory={(id) => <RecordTimeline entityType="calendar_settings" entityId={id} />}
          />
        </>
      )}
    </>
  );
}

function CalendarForm({
  initial,
  justSaved,
  onSavedChange,
}: {
  initial: CalendarSettings;
  justSaved: boolean;
  onSavedChange: (saved: boolean) => void;
}) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  const tzId = useId();
  const [weekdays, setWeekdays] = useState<number[]>(initial.working_weekdays);
  const [rules, setRules] = useState<Record<AftonKey, AftonRule>>(initial.afton_rules);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const readOnly = !initial.can_edit;

  const dirty =
    [...weekdays].sort().join() !== [...initial.working_weekdays].sort().join() ||
    AFTON_KEYS.some((key) => rules[key] !== initial.afton_rules[key]);
  const noWeekday = weekdays.length === 0;

  function toggleWeekday(day: number) {
    setWeekdays((current) =>
      current.includes(day) ? current.filter((d) => d !== day) : [...current, day].sort(),
    );
    onSavedChange(false);
  }

  function toggleAfton(key: AftonKey) {
    setRules((current) => ({
      ...current,
      [key]: current[key] === 'non_working' ? 'working' : 'non_working',
    }));
    onSavedChange(false);
  }

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!dirty || noWeekday) return;
    setSaving(true);
    setError(null);
    try {
      await saveCalendarSettings(organization.slug, {
        working_weekdays: weekdays,
        afton_rules: rules,
        expected_updated_at: initial.updated_at,
      });
      onSavedChange(true);
      await queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'settings'] });
    } catch (caught) {
      setError(settingsErrorMessage(caught));
    } finally {
      setSaving(false);
    }
  }

  return (
    <form onSubmit={onSubmit} noValidate>
      <fieldset className="settings-form" disabled={readOnly || saving}>
        {readOnly && <p className="settings-form__hint">{t('settings.readOnly')}</p>}
        <div className="settings-form__field">
          <label htmlFor={tzId}>{t('settings.workingDays.timeZone')}</label>
          <input id={tzId} type="text" value={initial.time_zone} readOnly disabled />
          <span className="settings-form__hint">{t('settings.workingDays.timeZoneHint')}</span>
        </div>

        <fieldset className="settings-form__field work-settings__group">
          <legend>{t('settings.workingDays.weekdaysTitle')}</legend>
          <div className="work-settings__weekdays">
            {WEEKDAYS.map((day) => (
              <label key={day} className="work-settings__check">
                <input
                  type="checkbox"
                  checked={weekdays.includes(day)}
                  onChange={() => toggleWeekday(day)}
                />
                {t(WEEKDAY_KEYS[day])}
              </label>
            ))}
          </div>
          {noWeekday && (
            <span className="settings-form__error" role="alert">
              {t('settings.workingDays.noWeekday')}
            </span>
          )}
        </fieldset>

        <fieldset className="settings-form__field work-settings__group">
          <legend>{t('settings.workingDays.aftnarTitle')}</legend>
          {AFTON_KEYS.map((key) => (
            <label key={key} className="work-settings__check">
              <input
                type="checkbox"
                checked={rules[key] === 'non_working'}
                onChange={() => toggleAfton(key)}
              />
              {t('settings.workingDays.aftonOff', { afton: t(HOLIDAY_LABEL_KEYS[key]) })}
            </label>
          ))}
        </fieldset>

        {!readOnly && (
          <div className="settings-form__actions">
            <button
              type="submit"
              className="button button--primary"
              disabled={!dirty || noWeekday || saving}
            >
              {t('settings.save')}
            </button>
            {justSaved && !dirty && (
              <span className="settings-form__status" role="status">
                {t('settings.saved')}
              </span>
            )}
            {error && (
              <span className="settings-form__error" role="alert">
                {error}
              </span>
            )}
          </div>
        )}
      </fieldset>
    </form>
  );
}

function HolidayList() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const [year, setYear] = useState(() => new Date().getFullYear());
  const holidays = useQuery({
    queryKey: ['org', organization.slug, 'calendar', 'holidays', year],
    queryFn: () => fetchHolidays(organization.slug, year),
  });

  return (
    <section className="settings-form__section work-settings__section">
      <div className="work-settings__year">
        <h2>{t('settings.workingDays.holidaysTitle', { year })}</h2>
        <button
          type="button"
          className="button"
          aria-label={t('settings.workingDays.previousYear')}
          onClick={() => setYear((y) => y - 1)}
        >
          ‹
        </button>
        <button
          type="button"
          className="button"
          aria-label={t('settings.workingDays.nextYear')}
          onClick={() => setYear((y) => y + 1)}
        >
          ›
        </button>
      </div>
      {holidays.isError && <p role="alert">{t('errors.generic')}</p>}
      {holidays.data && (
        <ul className="work-settings__list">
          {holidays.data.holidays.map((holiday) => (
            <li key={`${holiday.date}-${holiday.key}`}>
              <span className="work-settings__date">{formatShortDate(holiday.date)}</span>
              <span>
                {holiday.key in HOLIDAY_LABEL_KEYS
                  ? t(HOLIDAY_LABEL_KEYS[holiday.key as HolidayKey])
                  : holiday.key}
              </span>
              {holiday.kind === 'afton' && (
                <span className="work-settings__muted">
                  {holiday.is_working
                    ? t('settings.workingDays.aftonWorking')
                    : t('settings.workingDays.aftonOffShort')}
                </span>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

/** Client-side copy of the server's range rules; the server checks them again. */
function rangeProblem(value: RangeInput): string | null {
  if (!value.start_date || !value.end_date || !value.label.trim()) return 'required';
  if (value.end_date < value.start_date) return 'endBeforeStart';
  const days =
    (Date.parse(`${value.end_date}T00:00:00Z`) - Date.parse(`${value.start_date}T00:00:00Z`)) /
    86_400_000;
  if (days > MAX_RANGE_DAYS) return 'tooLong';
  if (value.label.trim().length > 100) return 'labelTooLong';
  return null;
}

const RANGE_ERROR_KEYS = {
  required: 'settings.workingDays.rangeRequired',
  endBeforeStart: 'settings.workingDays.rangeEndBeforeStart',
  tooLong: 'settings.workingDays.rangeTooLong',
  labelTooLong: 'settings.workingDays.rangeLabelTooLong',
} as const;

const SERVER_RANGE_ERRORS: Record<string, keyof typeof RANGE_ERROR_KEYS> = {
  range_end_before_start: 'endBeforeStart',
  range_too_long: 'tooLong',
};

function RangesSection({ canEdit }: { canEdit: boolean }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  const [showDeleted, setShowDeleted] = useState(false);
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const ranges = useQuery({
    queryKey: ['org', organization.slug, 'settings', 'calendar', 'ranges', showDeleted],
    queryFn: () => fetchRanges(organization.slug, showDeleted),
  });

  async function refresh() {
    await queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'settings'] });
    await queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'calendar'] });
  }

  async function run(action: () => Promise<unknown>) {
    setError(null);
    try {
      await action();
      await refresh();
    } catch (caught) {
      setError(settingsErrorMessage(caught));
    }
  }

  return (
    <section className="settings-form__section work-settings__section">
      <h2>{t('settings.workingDays.rangesTitle')}</h2>
      <label className="work-settings__check">
        <input
          type="checkbox"
          checked={showDeleted}
          onChange={(event) => setShowDeleted(event.target.checked)}
        />
        {t('settings.workingDays.showDeleted')}
      </label>
      {ranges.data && ranges.data.ranges.length === 0 && (
        <p className="work-settings__muted">{t('settings.workingDays.noRanges')}</p>
      )}
      {ranges.data && ranges.data.ranges.length > 0 && (
        <ul className="work-settings__list">
          {ranges.data.ranges.map((range) =>
            editing === range.id ? (
              <li key={range.id}>
                <RangeForm
                  initial={range}
                  onCancel={() => setEditing(null)}
                  onSubmit={async (value) => {
                    await updateRange(organization.slug, range.id, value);
                    setEditing(null);
                    await refresh();
                  }}
                />
              </li>
            ) : (
              <RangeRow
                key={range.id}
                range={range}
                canEdit={canEdit}
                onEdit={() => setEditing(range.id)}
                onDelete={() => run(() => deleteRange(organization.slug, range.id))}
                onRestore={() => run(() => restoreRange(organization.slug, range.id))}
              />
            ),
          )}
        </ul>
      )}
      {error && (
        <p className="settings-form__error" role="alert">
          {error}
        </p>
      )}
      {canEdit &&
        (adding ? (
          <RangeForm
            onCancel={() => setAdding(false)}
            onSubmit={async (value) => {
              await createRange(organization.slug, value);
              setAdding(false);
              await refresh();
            }}
          />
        ) : (
          <button type="button" className="button" onClick={() => setAdding(true)}>
            {t('settings.workingDays.addRange')}
          </button>
        ))}
    </section>
  );
}

function RangeRow({
  range,
  canEdit,
  onEdit,
  onDelete,
  onRestore,
}: {
  range: NonWorkingRange;
  canEdit: boolean;
  onEdit: () => void;
  onDelete: () => void;
  onRestore: () => void;
}) {
  const { t } = useTranslation();
  const deleted = range.deleted_at !== null;
  return (
    <li className={deleted ? 'work-settings__deleted' : undefined}>
      <span className="work-settings__date">
        {formatShortDate(range.start_date)} – {formatShortDate(range.end_date)}
      </span>
      <span>{range.label}</span>
      {deleted && <span className="work-settings__muted">{t('settings.workingDays.deleted')}</span>}
      {canEdit && !deleted && (
        <>
          <button type="button" className="button button--link" onClick={onEdit}>
            {t('settings.workingDays.editRange')}
          </button>
          <button type="button" className="button button--link" onClick={onDelete}>
            {t('settings.workingDays.deleteRange')}
          </button>
        </>
      )}
      {canEdit && deleted && (
        <button type="button" className="button button--link" onClick={onRestore}>
          {t('settings.workingDays.restoreRange')}
        </button>
      )}
    </li>
  );
}

function RangeForm({
  initial,
  onSubmit,
  onCancel,
}: {
  initial?: NonWorkingRange;
  onSubmit: (value: RangeInput) => Promise<void>;
  onCancel: () => void;
}) {
  const { t } = useTranslation();
  const ids = { start: useId(), end: useId(), label: useId() };
  const [value, setValue] = useState<RangeInput>({
    start_date: initial?.start_date ?? '',
    end_date: initial?.end_date ?? '',
    label: initial?.label ?? '',
  });
  const [problem, setProblem] = useState<keyof typeof RANGE_ERROR_KEYS | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const found = rangeProblem(value) as keyof typeof RANGE_ERROR_KEYS | null;
    setProblem(found);
    setError(null);
    if (found) return;
    setSaving(true);
    try {
      await onSubmit({ ...value, label: value.label.trim() });
    } catch (caught) {
      const mapped = caught instanceof ApiError ? SERVER_RANGE_ERRORS[caught.code] : undefined;
      if (mapped) setProblem(mapped);
      else setError(settingsErrorMessage(caught));
    } finally {
      setSaving(false);
    }
  }

  return (
    <form className="work-settings__range-form" onSubmit={submit} noValidate>
      <fieldset className="settings-form" disabled={saving}>
        <label className="settings-form__field" htmlFor={ids.start}>
          <span>{t('settings.workingDays.from')}</span>
          <input
            id={ids.start}
            type="date"
            value={value.start_date}
            onChange={(event) => setValue((v) => ({ ...v, start_date: event.target.value }))}
          />
        </label>
        <label className="settings-form__field" htmlFor={ids.end}>
          <span>{t('settings.workingDays.to')}</span>
          <input
            id={ids.end}
            type="date"
            value={value.end_date}
            onChange={(event) => setValue((v) => ({ ...v, end_date: event.target.value }))}
          />
        </label>
        <label className="settings-form__field" htmlFor={ids.label}>
          <span>{t('settings.workingDays.label')}</span>
          <input
            id={ids.label}
            type="text"
            maxLength={100}
            value={value.label}
            onChange={(event) => setValue((v) => ({ ...v, label: event.target.value }))}
          />
        </label>
        {problem && (
          <span className="settings-form__error" role="alert">
            {t(RANGE_ERROR_KEYS[problem])}
          </span>
        )}
        {error && (
          <span className="settings-form__error" role="alert">
            {error}
          </span>
        )}
        <div className="settings-form__actions">
          <button type="submit" className="button button--primary">
            {t('settings.save')}
          </button>
          <button type="button" className="button" onClick={onCancel}>
            {t('settings.workingDays.cancel')}
          </button>
        </div>
      </fieldset>
    </form>
  );
}
