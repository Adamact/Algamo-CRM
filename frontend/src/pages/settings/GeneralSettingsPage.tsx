import { useQuery, useQueryClient } from '@tanstack/react-query';
import { type FormEvent, useEffect, useId, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useBlocker, useNavigate } from 'react-router';

import {
  changeSlug,
  checkSlug,
  fetchGeneralSettings,
  type GeneralSettings,
  saveGeneralSettings,
} from '@/api/orgSettings';
import { RestoreKomIgang } from '@/components/onboarding/RestoreKomIgang';
import { PageHeader } from '@/components/shell/PageHeader';
import { RouteSkeleton } from '@/components/states/RouteSkeleton';
import { RecordTimeline } from '@/components/timeline/RecordTimeline';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { ACCENT_COLORS, ACCENT_NAMES } from '@/org/accent';
import { orgPath, useOrg } from '@/org/useOrg';
import { intlLocale } from '@/i18n/locale';

const CURRENCIES = ['SEK', 'EUR', 'NOK', 'DKK', 'USD'] as const;
// Literal catalog keys (check-i18n and the typed catalog see them).
const KIND_KEYS = {
  company: 'settings.kinds.company',
  association: 'settings.kinds.association',
  other: 'settings.kinds.other',
} as const;
const LOCALE_KEYS = { sv: 'settings.locales.sv', en: 'settings.locales.en' } as const;
const COLOR_KEYS = {
  slate: 'settings.colors.slate',
  blue: 'settings.colors.blue',
  green: 'settings.colors.green',
  amber: 'settings.colors.amber',
  red: 'settings.colors.red',
  violet: 'settings.colors.violet',
  teal: 'settings.colors.teal',
  pink: 'settings.colors.pink',
} as const;
const SLUG_ERROR_KEYS: Record<
  string,
  'settings.slug.slug_taken' | 'settings.slug.slug_reserved' | 'settings.slug.slug_invalid'
> = {
  slug_taken: 'settings.slug.slug_taken',
  slug_reserved: 'settings.slug.slug_reserved',
  slug_invalid: 'settings.slug.slug_invalid',
};
const KINDS = Object.keys(KIND_KEYS) as (keyof typeof KIND_KEYS)[];
const LOCALES = Object.keys(LOCALE_KEYS) as (keyof typeof LOCALE_KEYS)[];

type Form = Pick<
  GeneralSettings,
  'name' | 'kind' | 'default_locale' | 'time_zone' | 'currency' | 'accent_color'
>;

function timeZones(): string[] {
  try {
    return Intl.supportedValuesOf('timeZone');
  } catch {
    return ['Europe/Stockholm'];
  }
}

/** Allmänt: name, type, language, time zone, currency, colour and (owner) the address. */
export function GeneralSettingsPage() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  // Lives here: a save refetches the settings and starts the form over.
  const [justSaved, setJustSaved] = useState(false);
  const settings = useQuery({
    queryKey: ['org', organization.slug, 'settings', 'general'],
    queryFn: () => fetchGeneralSettings(organization.slug),
  });

  return (
    <>
      <PageHeader title={t('settings.sections.general')} />
      {settings.isPending ? (
        <RouteSkeleton />
      ) : settings.isError ? (
        <p role="alert">
          {settings.error instanceof ApiError ? errorMessage(settings.error) : t('errors.generic')}
        </p>
      ) : (
        // A new server version (after a save) starts the form over.
        <GeneralForm
          key={settings.data.updated_at}
          initial={settings.data}
          justSaved={justSaved}
          onSavedChange={setJustSaved}
        />
      )}
    </>
  );
}

function GeneralForm({
  initial,
  justSaved,
  onSavedChange,
}: {
  initial: GeneralSettings;
  justSaved: boolean;
  onSavedChange: (saved: boolean) => void;
}) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  const ids = { name: useId(), kind: useId(), locale: useId(), tz: useId(), currency: useId() };
  const zones = useMemo(() => timeZones(), []);

  const start: Form = {
    name: initial.name,
    kind: initial.kind,
    default_locale: initial.default_locale,
    time_zone: initial.time_zone,
    currency: initial.currency,
    accent_color: initial.accent_color,
  };
  const [form, setForm] = useState<Form>(start);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [showHistory, setShowHistory] = useState(false);

  const changed = (Object.keys(start) as (keyof Form)[]).filter((key) => form[key] !== start[key]);
  const dirty = changed.length > 0;
  const readOnly = !initial.can_edit;

  // Leaving with unsaved changes asks first.
  const blocker = useBlocker(dirty && !saving);
  useEffect(() => {
    if (blocker.state !== 'blocked') return;
    if (window.confirm(t('settings.unsavedConfirm'))) blocker.proceed();
    else blocker.reset();
  }, [blocker, t]);

  function set<K extends keyof Form>(key: K, value: Form[K]) {
    setForm((current) => ({ ...current, [key]: value }));
    onSavedChange(false);
  }

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!dirty) return;
    setSaving(true);
    setError(null);
    setFieldErrors({});
    try {
      const patch = Object.fromEntries(changed.map((key) => [key, form[key]]));
      await saveGeneralSettings(organization.slug, {
        ...patch,
        expected_updated_at: initial.updated_at,
      });
      onSavedChange(true);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'context'] }),
        queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'settings'] }),
      ]);
    } catch (caught) {
      if (caught instanceof ApiError && caught.code === 'validation_error') {
        const fields = (caught.details.fields ?? {}) as Record<string, string>;
        setFieldErrors(
          Object.fromEntries(Object.keys(fields).map((field) => [field, t('settings.invalid')])),
        );
      } else {
        setError(caught instanceof ApiError ? errorMessage(caught) : t('errors.generic'));
      }
    } finally {
      setSaving(false);
    }
  }

  const updated = initial.updated_by
    ? t('settings.lastChanged', {
        name: initial.updated_by.name,
        date: new Intl.DateTimeFormat(intlLocale(), {
          dateStyle: 'medium',
          timeStyle: 'short',
          timeZone: organization.time_zone,
        }).format(new Date(initial.updated_at)),
      })
    : null;

  return (
    <>
      <form onSubmit={onSubmit} noValidate>
        <fieldset className="settings-form" disabled={readOnly || saving}>
          {readOnly && <p className="settings-form__hint">{t('settings.readOnly')}</p>}
          <label className="settings-form__field" htmlFor={ids.name}>
            <span>{t('settings.fields.name')}</span>
            <input
              id={ids.name}
              type="text"
              required
              minLength={2}
              maxLength={100}
              value={form.name}
              aria-invalid={Boolean(fieldErrors.name)}
              onChange={(event) => set('name', event.target.value)}
            />
            {fieldErrors.name && <span className="settings-form__error">{fieldErrors.name}</span>}
          </label>

          <label className="settings-form__field" htmlFor={ids.kind}>
            <span>{t('settings.fields.kind')}</span>
            <select
              id={ids.kind}
              value={form.kind}
              onChange={(event) => set('kind', event.target.value as Form['kind'])}
            >
              {KINDS.map((kind) => (
                <option key={kind} value={kind}>
                  {t(KIND_KEYS[kind])}
                </option>
              ))}
            </select>
          </label>

          <label className="settings-form__field" htmlFor={ids.locale}>
            <span>{t('settings.fields.locale')}</span>
            <select
              id={ids.locale}
              value={form.default_locale}
              onChange={(event) =>
                set('default_locale', event.target.value as Form['default_locale'])
              }
            >
              {LOCALES.map((locale) => (
                <option key={locale} value={locale}>
                  {t(LOCALE_KEYS[locale])}
                </option>
              ))}
            </select>
          </label>

          <label className="settings-form__field" htmlFor={ids.tz}>
            <span>{t('settings.fields.timeZone')}</span>
            <input
              id={ids.tz}
              type="text"
              list={`${ids.tz}-zones`}
              value={form.time_zone}
              aria-invalid={Boolean(fieldErrors.time_zone)}
              onChange={(event) => set('time_zone', event.target.value)}
            />
            <datalist id={`${ids.tz}-zones`}>
              {zones.map((zone) => (
                <option key={zone} value={zone} />
              ))}
            </datalist>
            {fieldErrors.time_zone && (
              <span className="settings-form__error">{fieldErrors.time_zone}</span>
            )}
          </label>

          <label className="settings-form__field" htmlFor={ids.currency}>
            <span>{t('settings.fields.currency')}</span>
            <select
              id={ids.currency}
              value={form.currency}
              onChange={(event) => set('currency', event.target.value as Form['currency'])}
            >
              {CURRENCIES.map((currency) => (
                <option key={currency} value={currency}>
                  {currency}
                </option>
              ))}
            </select>
          </label>

          <fieldset className="settings-form__field settings-form__swatches">
            <legend>{t('settings.fields.color')}</legend>
            {ACCENT_NAMES.map((name) => (
              <label key={name} className="settings-form__swatch">
                <input
                  type="radio"
                  name="accent_color"
                  value={name}
                  checked={form.accent_color === name}
                  aria-label={t(COLOR_KEYS[name])}
                  onChange={() => set('accent_color', name)}
                />
                <span style={{ background: ACCENT_COLORS[name] }} aria-hidden="true" />
              </label>
            ))}
          </fieldset>

          {!readOnly && (
            <div className="settings-form__actions">
              <button type="submit" className="button button--primary" disabled={!dirty || saving}>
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

      {initial.can_change_slug && <SlugForm current={initial.slug} />}

      <div className="settings-form__meta">
        {updated && <p>{updated}</p>}
        <button type="button" className="button" onClick={() => setShowHistory((v) => !v)}>
          {showHistory ? t('settings.hideHistory') : t('settings.showHistory')}
        </button>
        {showHistory && <RecordTimeline entityType="organization" entityId={organization.id} />}
        <RestoreKomIgang />
      </div>
    </>
  );
}

/** The owner's "Adress": crm.algamo.se/o/<slug>, with a live availability check. */
function SlugForm({ current }: { current: string }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const id = useId();
  const [slug, setSlug] = useState(current);
  const [check, setCheck] = useState<{ slug: string; reason: string | null } | null>(null);
  const [error, setError] = useState<string | null>(null);

  const candidate = slug.trim();
  const changed = candidate !== current;

  useEffect(() => {
    if (!changed) return;
    let cancelled = false;
    const timer = setTimeout(() => {
      void checkSlug(organization.slug, candidate).then(
        (result) => {
          if (!cancelled) setCheck({ slug: candidate, reason: result.reason });
        },
        () => undefined,
      );
    }, 300);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [candidate, changed, organization.slug]);

  const checked = check?.slug === candidate ? check : null;
  const reasonKey = changed && checked?.reason ? SLUG_ERROR_KEYS[checked.reason] : undefined;
  const reason = reasonKey ? t(reasonKey) : null;

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    try {
      const result = await changeSlug(organization.slug, candidate);
      await queryClient.invalidateQueries({ queryKey: ['me', 'organizations'] });
      await navigate(orgPath(result.slug, '/settings/general'), { replace: true });
    } catch (caught) {
      setError(
        caught instanceof ApiError && SLUG_ERROR_KEYS[caught.code]
          ? t(SLUG_ERROR_KEYS[caught.code]!)
          : caught instanceof ApiError
            ? errorMessage(caught)
            : t('errors.generic'),
      );
    }
  }

  return (
    <form className="settings-form settings-form__section" onSubmit={onSubmit} noValidate>
      <div className="settings-form__field">
        <label htmlFor={id}>{t('settings.fields.slug')}</label>
        <span className="settings-form__slug">
          <span className="settings-form__prefix">{t('settings.slug.prefix')}</span>
          <input
            id={id}
            type="text"
            value={slug}
            aria-invalid={Boolean(reason)}
            onChange={(event) => setSlug(event.target.value.toLowerCase())}
          />
        </span>
        {reason && <span className="settings-form__error">{reason}</span>}
        {changed && !reason && (
          <span className="settings-form__warning">{t('settings.slug.warning')}</span>
        )}
      </div>
      <div className="settings-form__actions">
        <button type="submit" className="button" disabled={!changed || Boolean(reason) || !checked}>
          {t('settings.slug.save')}
        </button>
        {error && (
          <span className="settings-form__error" role="alert">
            {error}
          </span>
        )}
      </div>
    </form>
  );
}
