import { useQueryClient } from '@tanstack/react-query';
import { type FormEvent, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import {
  createPackage,
  deletePackage,
  type Obligation,
  type PackageInput,
  packagesKey,
  reorderPackages,
  type SponsorshipPackage,
  updatePackage,
  usePackages,
} from '@/api/sponsorship';
import { PageHeader } from '@/components/shell/PageHeader';
import { RouteSkeleton } from '@/components/states/RouteSkeleton';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { amountInput, formatAmount, parseSwedishAmount } from '@/lib/money';
import { usePermission } from '@/org/usePermission';
import { useOrg } from '@/org/useOrg';

import '@/features/sponsorship/sponsorship.css';

// Arrow symbols for the reorder buttons (their names are in aria-label).
const UP = '↑';
const DOWN = '↓';

/**
 * Inställningar → Sponsorpaket (#49), for organizations with a sponsorship pipeline:
 * every member reads, owners and admins edit, reorder and deactivate.
 */
export function SponsorPackagesSettingsPage() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  const canEdit = usePermission('org.settings.update');
  const packages = usePackages();
  const [editing, setEditing] = useState<string | 'new' | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function run(action: () => Promise<unknown>) {
    setError(null);
    try {
      await action();
      await queryClient.invalidateQueries({ queryKey: packagesKey(organization.slug) });
      return true;
    } catch (caught) {
      setError(caught instanceof ApiError ? packageError(caught, t) : t('errors.generic'));
      return false;
    }
  }

  const list = packages.data ?? [];

  function move(index: number, step: -1 | 1) {
    const ids = list.map((p) => p.id);
    const target = index + step;
    if (target < 0 || target >= ids.length) return;
    [ids[index], ids[target]] = [ids[target]!, ids[index]!];
    void run(() => reorderPackages(organization.slug, ids));
  }

  return (
    <>
      <PageHeader title={t('settings.sections.sponsorPackages')} />
      {!canEdit && <p className="settings-form__hint">{t('settings.readOnly')}</p>}
      {packages.isPending ? (
        <RouteSkeleton />
      ) : (
        <ul className="sponsorship__packages">
          {list.map((p, index) =>
            editing === p.id ? (
              <li key={p.id}>
                <PackageForm
                  initial={p}
                  onCancel={() => setEditing(null)}
                  onSave={async (body) => {
                    if (await run(() => updatePackage(organization.slug, p.id, body))) {
                      setEditing(null);
                    }
                  }}
                />
              </li>
            ) : (
              <li key={p.id} className="sponsorship__package">
                <div>
                  <strong>
                    {p.is_active ? p.name : t('sponsorship.inactive', { name: p.name })}
                  </strong>
                  {p.min_amount_minor !== null && (
                    <span className="record-page__muted">
                      {' '}
                      {t('sponsorship.minAmount', { amount: formatAmount(p.min_amount_minor) })}
                    </span>
                  )}
                  {p.description && <p className="record-page__muted">{p.description}</p>}
                </div>
                {canEdit && (
                  <span className="sponsorship__actions">
                    <button
                      type="button"
                      className="button button--link"
                      aria-label={t('sponsorship.moveUp', { name: p.name })}
                      disabled={index === 0}
                      onClick={() => move(index, -1)}
                    >
                      {UP}
                    </button>
                    <button
                      type="button"
                      className="button button--link"
                      aria-label={t('sponsorship.moveDown', { name: p.name })}
                      disabled={index === list.length - 1}
                      onClick={() => move(index, 1)}
                    >
                      {DOWN}
                    </button>
                    <button
                      type="button"
                      className="button button--link"
                      onClick={() => setEditing(p.id)}
                    >
                      {t('sponsorship.edit')}
                    </button>
                    <button
                      type="button"
                      className="button button--link"
                      onClick={() =>
                        void run(() =>
                          updatePackage(organization.slug, p.id, { is_active: !p.is_active }),
                        )
                      }
                    >
                      {p.is_active ? t('sponsorship.deactivate') : t('sponsorship.activate')}
                    </button>
                    <button
                      type="button"
                      className="button button--link"
                      onClick={() => void run(() => deletePackage(organization.slug, p.id))}
                    >
                      {t('sponsorship.remove')}
                    </button>
                  </span>
                )}
              </li>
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
        (editing === 'new' ? (
          <PackageForm
            onCancel={() => setEditing(null)}
            onSave={async (body) => {
              if (await run(() => createPackage(organization.slug, body))) setEditing(null);
            }}
          />
        ) : (
          <button
            type="button"
            className="button button--primary"
            onClick={() => setEditing('new')}
          >
            {t('sponsorship.newPackage')}
          </button>
        ))}
    </>
  );
}

function packageError(
  error: ApiError,
  t: (key: 'sponsorship.nameTaken' | 'sponsorship.inUse') => string,
) {
  if (error.code === 'package_name_taken') return t('sponsorship.nameTaken');
  if (error.code === 'package_in_use') return t('sponsorship.inUse');
  return errorMessage(error);
}

function PackageForm({
  initial,
  onSave,
  onCancel,
}: {
  initial?: SponsorshipPackage;
  onSave: (body: PackageInput) => Promise<void>;
  onCancel: () => void;
}) {
  const { t } = useTranslation();
  const ids = { name: useId(), description: useId(), min: useId() };
  const [name, setName] = useState(initial?.name ?? '');
  const [description, setDescription] = useState(initial?.description ?? '');
  const [min, setMin] = useState(amountInput(initial?.min_amount_minor ?? null));
  const [obligations, setObligations] = useState<Obligation[]>(initial?.default_obligations ?? []);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const parsed = min.trim() ? parseSwedishAmount(min) : null;
    if (!name.trim()) return setError(t('sponsorship.nameRequired'));
    if (min.trim() && parsed === null) return setError(t('deals.invalidAmount'));
    setError(null);
    await onSave({
      name: name.trim(),
      description: description.trim() || null,
      min_amount_minor: parsed,
      default_obligations: obligations.filter((o) => o.description.trim()),
    });
  }

  return (
    <form className="settings-form sponsorship__package-form" onSubmit={submit} noValidate>
      <label className="settings-form__field" htmlFor={ids.name}>
        <span>{t('fields.sponsorship_package.name.label')}</span>
        <input
          id={ids.name}
          type="text"
          maxLength={100}
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
      </label>
      <label className="settings-form__field" htmlFor={ids.description}>
        <span>{t('fields.sponsorship_package.description.label')}</span>
        <input
          id={ids.description}
          type="text"
          maxLength={2000}
          value={description}
          onChange={(e) => setDescription(e.target.value)}
        />
      </label>
      <label className="settings-form__field" htmlFor={ids.min}>
        <span>{t('fields.sponsorship_package.min_amount.label')}</span>
        <input
          id={ids.min}
          type="text"
          inputMode="decimal"
          value={min}
          onChange={(e) => setMin(e.target.value)}
        />
      </label>
      <fieldset className="settings-form__field sponsorship__obligations">
        <legend>{t('fields.sponsorship_package.default_obligations.label')}</legend>
        {obligations.map((o, index) => (
          <input
            key={o.id}
            type="text"
            maxLength={500}
            aria-label={t('sponsorship.obligation', { n: index + 1 })}
            value={o.description}
            onChange={(e) =>
              setObligations((all) =>
                all.map((x) => (x.id === o.id ? { ...x, description: e.target.value } : x)),
              )
            }
          />
        ))}
        <button
          type="button"
          className="button button--link"
          onClick={() =>
            setObligations((all) => [
              ...all,
              { id: crypto.randomUUID(), type: 'other', description: '' },
            ])
          }
        >
          {t('sponsorship.addObligation')}
        </button>
      </fieldset>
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
          {t('companies.cancel')}
        </button>
      </div>
    </form>
  );
}
