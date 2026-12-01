import { type FormEvent, useEffect, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import {
  checkSlug,
  createOrganization,
  type CreatedOrganization,
  type NewOrganization,
  type OrganizationKind,
  type OrganizationTemplate,
  type SlugCheck,
} from '@/api/adminOrganizations';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';

const KINDS: readonly OrganizationKind[] = ['company', 'association', 'other'];
const KIND_KEYS = {
  company: 'settings.kinds.company',
  association: 'settings.kinds.association',
  other: 'settings.kinds.other',
} as const;
const LOCALES = ['sv', 'en'] as const;
const LOCALE_KEYS = { sv: 'settings.locales.sv', en: 'settings.locales.en' } as const;
const TEMPLATES: readonly OrganizationTemplate[] = ['sales_b2b', 'sponsorship', 'empty'];
const TEMPLATE_KEYS = {
  sales_b2b: 'admin.templates.sales_b2b',
  sponsorship: 'admin.templates.sponsorship',
  empty: 'admin.templates.empty',
} as const;
const SLUG_KEYS = {
  slug_taken: 'admin.slug.slug_taken',
  slug_reserved: 'admin.slug.slug_reserved',
  slug_invalid: 'admin.slug.slug_invalid',
} as const;

const SLUG_DELAY_MS = 300;

/** "Skapa organisation": name, address (generated from the name until edited), type,
 * language, template and the first owner (#28). */
export function CreateOrganizationForm({
  onCreated,
}: {
  onCreated: (created: CreatedOrganization) => void;
}) {
  const { t } = useTranslation();
  const id = useId();
  const [form, setForm] = useState<NewOrganization>({
    name: '',
    slug: '',
    kind: 'company',
    locale: 'sv',
    template: 'sales_b2b',
    owner_email: '',
    admin_is_owner: false,
  });
  const [slugEdited, setSlugEdited] = useState(false);
  const [slugCheck, setSlugCheck] = useState<SlugCheck | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const set = <K extends keyof NewOrganization>(key: K, value: NewOrganization[K]) =>
    setForm((current) => ({ ...current, [key]: value }));

  // The address follows the name until the admin edits it; availability is live.
  useEffect(() => {
    const query = slugEdited ? { slug: form.slug } : { name: form.name };
    if (!(query.slug ?? query.name)?.trim()) return;
    let cancelled = false;
    const timer = window.setTimeout(() => {
      checkSlug(query)
        .then((result) => {
          if (cancelled) return;
          setSlugCheck(result);
          if (!slugEdited) setForm((current) => ({ ...current, slug: result.slug }));
        })
        .catch(() => {
          if (!cancelled) setSlugCheck(null);
        });
    }, SLUG_DELAY_MS);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [form.name, form.slug, slugEdited]);

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setSaving(true);
    try {
      const created = await createOrganization({
        ...form,
        owner_email: form.admin_is_owner ? null : (form.owner_email ?? '').trim(),
      });
      onCreated(created);
    } catch (caught) {
      if (caught instanceof ApiError && caught.code in SLUG_KEYS) {
        setError(t(SLUG_KEYS[caught.code as keyof typeof SLUG_KEYS]));
      } else if (caught instanceof ApiError && caught.code === 'validation_error') {
        setError(t('admin.create.invalid'));
      } else {
        setError(caught instanceof ApiError ? errorMessage(caught) : t('errors.generic'));
      }
    } finally {
      setSaving(false);
    }
  }

  // An empty name/address shows no verdict (a stale one from before is ignored).
  const hasQuery = (slugEdited ? form.slug : form.name).trim() !== '';
  const slugProblem = hasQuery && slugCheck && !slugCheck.available && slugCheck.reason;
  const canSubmit =
    form.name.trim().length >= 2 &&
    form.slug.length >= 3 &&
    !slugProblem &&
    (form.admin_is_owner || (form.owner_email ?? '').includes('@'));

  return (
    <form className="settings-form admin-create" onSubmit={onSubmit} noValidate>
      <fieldset className="settings-form" disabled={saving}>
        <legend className="admin-create__title">{t('admin.create.title')}</legend>

        <label className="settings-form__field" htmlFor={`${id}-name`}>
          <span>{t('admin.fields.name')}</span>
          <input
            id={`${id}-name`}
            type="text"
            maxLength={100}
            value={form.name}
            onChange={(event) => set('name', event.target.value)}
          />
        </label>

        <div className="settings-form__field">
          <label htmlFor={`${id}-slug`}>{t('admin.fields.slug')}</label>
          <span className="settings-form__slug">
            <span className="settings-form__prefix">{t('settings.slug.prefix')}</span>
            <input
              id={`${id}-slug`}
              type="text"
              maxLength={40}
              value={form.slug}
              onChange={(event) => {
                setSlugEdited(true);
                set('slug', event.target.value.toLowerCase());
              }}
            />
          </span>
          {slugProblem && (
            <span className="settings-form__error" role="alert">
              {t(SLUG_KEYS[slugProblem])}
            </span>
          )}
        </div>

        <label className="settings-form__field" htmlFor={`${id}-kind`}>
          <span>{t('admin.fields.kind')}</span>
          <select
            id={`${id}-kind`}
            value={form.kind}
            onChange={(event) => set('kind', event.target.value as OrganizationKind)}
          >
            {KINDS.map((kind) => (
              <option key={kind} value={kind}>
                {t(KIND_KEYS[kind])}
              </option>
            ))}
          </select>
        </label>

        <label className="settings-form__field" htmlFor={`${id}-locale`}>
          <span>{t('admin.fields.locale')}</span>
          <select
            id={`${id}-locale`}
            value={form.locale}
            onChange={(event) => set('locale', event.target.value as 'sv' | 'en')}
          >
            {LOCALES.map((locale) => (
              <option key={locale} value={locale}>
                {t(LOCALE_KEYS[locale])}
              </option>
            ))}
          </select>
        </label>

        <label className="settings-form__field" htmlFor={`${id}-template`}>
          <span>{t('admin.fields.template')}</span>
          <select
            id={`${id}-template`}
            value={form.template}
            onChange={(event) => set('template', event.target.value as OrganizationTemplate)}
          >
            {TEMPLATES.map((template) => (
              <option key={template} value={template}>
                {t(TEMPLATE_KEYS[template])}
              </option>
            ))}
          </select>
        </label>

        <label className="admin-create__check">
          <input
            type="checkbox"
            checked={form.admin_is_owner}
            onChange={(event) => set('admin_is_owner', event.target.checked)}
          />
          {t('admin.fields.adminIsOwner')}
        </label>

        {!form.admin_is_owner && (
          <label className="settings-form__field" htmlFor={`${id}-owner`}>
            <span>{t('admin.fields.ownerEmail')}</span>
            <input
              id={`${id}-owner`}
              type="email"
              autoComplete="off"
              value={form.owner_email ?? ''}
              onChange={(event) => set('owner_email', event.target.value)}
            />
          </label>
        )}

        <div className="settings-form__actions">
          <button type="submit" className="button button--primary" disabled={!canSubmit}>
            {t('admin.create.submit')}
          </button>
          {error && (
            <span className="settings-form__error" role="alert">
              {error}
            </span>
          )}
        </div>
      </fieldset>
    </form>
  );
}
