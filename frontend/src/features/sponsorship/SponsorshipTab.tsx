import { useQueryClient } from '@tanstack/react-query';
import { type FormEvent, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { patchRecord, useRefreshRecord } from '@/api/patchRecord';
import {
  type Contribution,
  type ContributionInput,
  CONTRIBUTION_TYPES,
  type ContributionType,
  contributionsKey,
  createContribution,
  deleteContribution,
  updateContribution,
  useContributions,
  usePackages,
} from '@/api/sponsorship';
import { useToast } from '@/components/toast/Toast';
import type { RecordTabProps } from '@/features/record-page/recordTabs';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { amountInput, formatAmount, parseSwedishAmount } from '@/lib/money';
import { usePermission } from '@/org/usePermission';
import { useOrg } from '@/org/useOrg';

import { ObligationsGroup } from './ObligationsGroup';
import './sponsorship.css';

const TYPE_KEYS = {
  money: 'fields.deal_contribution.type.money',
  product: 'fields.deal_contribution.type.product',
  service: 'fields.deal_contribution.type.service',
  discount: 'fields.deal_contribution.type.discount',
} as const;
const STATUS_KEYS = {
  promised: 'fields.deal_contribution.status.promised',
  received: 'fields.deal_contribution.status.received',
} as const;
const SEASON = /^(\d{4})\/(\d{2})$/;

/** `2026/27` with consecutive years, or empty. */
export function isSeason(value: string): boolean {
  if (!value.trim()) return true;
  const match = SEASON.exec(value.trim());
  return Boolean(match && (Number(match[1]) + 1) % 100 === Number(match[2]));
}

/** "Sponsring" on a sponsorship deal (#49): Paket, Säsong and the Bidrag list. */
export function SponsorshipTab({ record }: RecordTabProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const refresh = useRefreshRecord('deal');
  const canWrite = usePermission('records.write');
  const readOnly = !canWrite || Boolean(record.deleted_at);
  const packages = usePackages();
  const ids = { package: useId(), season: useId() };
  const currentPackage = (record.sponsorship_package_id as string | null) ?? '';
  const currentSeason = (record.season as string | null) ?? '';
  const [season, setSeason] = useState(currentSeason);
  const seasonValid = isSeason(season);

  async function save(field: string, expected: unknown, value: unknown) {
    try {
      await patchRecord(organization.slug, 'deal', record.id, [{ field, expected, value }]);
      await refresh(record.id);
    } catch (caught) {
      toast({ message: caught instanceof ApiError ? errorMessage(caught) : t('errors.generic') });
    }
  }

  const options = (packages.data ?? []).filter((p) => p.is_active || p.id === currentPackage);

  return (
    <div className="sponsorship">
      <div className="sponsorship__fields">
        <label className="company-form__field" htmlFor={ids.package}>
          <span>{t('fields.deal.sponsorship_package.label')}</span>
          <select
            id={ids.package}
            value={currentPackage}
            disabled={readOnly}
            onChange={(event) =>
              void save(
                'sponsorship_package_id',
                currentPackage || null,
                event.target.value || null,
              )
            }
          >
            <option value="">{t('sponsorship.noPackage')}</option>
            {options.map((p) => (
              <option key={p.id} value={p.id}>
                {p.is_active ? p.name : t('sponsorship.inactive', { name: p.name })}
              </option>
            ))}
          </select>
        </label>
        <label className="company-form__field" htmlFor={ids.season}>
          <span>{t('fields.deal.season.label')}</span>
          <input
            id={ids.season}
            value={season}
            placeholder={t('sponsorship.seasonPlaceholder')}
            readOnly={readOnly}
            aria-invalid={!seasonValid}
            onChange={(event) => setSeason(event.target.value)}
            onBlur={() => {
              if (seasonValid && season.trim() !== currentSeason) {
                void save('season', currentSeason || null, season.trim() || null);
              }
            }}
          />
          {!seasonValid && (
            <span className="company-form__error">{t('sponsorship.invalidSeason')}</span>
          )}
        </label>
      </div>
      <ContributionList
        dealId={record.id}
        currency={(record.currency as string) ?? 'SEK'}
        readOnly={readOnly}
      />
      <ObligationsGroup
        dealId={record.id}
        readOnly={readOnly}
        hasPackage={Boolean(currentPackage)}
      />
    </div>
  );
}

function ContributionList({
  dealId,
  currency,
  readOnly,
}: {
  dealId: string;
  currency: string;
  readOnly: boolean;
}) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  const refresh = useRefreshRecord('deal');
  const toast = useToast();
  const contributions = useContributions(dealId);
  const [editing, setEditing] = useState<string | 'new' | null>(null);
  const rows = contributions.data ?? [];
  const total = rows.reduce((sum, c) => sum + (c.estimated_value_minor ?? 0), 0);
  const received = rows
    .filter((c) => c.status === 'received')
    .reduce((sum, c) => sum + (c.estimated_value_minor ?? 0), 0);

  async function after() {
    await queryClient.invalidateQueries({ queryKey: contributionsKey(organization.slug, dealId) });
    await refresh(dealId);
  }

  async function run(action: () => Promise<unknown>) {
    try {
      await action();
      await after();
    } catch (caught) {
      toast({ message: caught instanceof ApiError ? errorMessage(caught) : t('errors.generic') });
      throw caught;
    }
  }

  return (
    <section className="sponsorship__contributions">
      <h2>{t('sponsorship.contributions')}</h2>
      {rows.length === 0 && (
        <p className="record-page__muted">{t('sponsorship.noContributions')}</p>
      )}
      <ul className="sponsorship__list">
        {rows.map((c) =>
          editing === c.id ? (
            <li key={c.id}>
              <ContributionForm
                initial={c}
                onCancel={() => setEditing(null)}
                onSave={async (body) => {
                  await run(() => updateContribution(organization.slug, dealId, c.id, body));
                  setEditing(null);
                }}
              />
            </li>
          ) : (
            <li key={c.id} className="sponsorship__row">
              <span className="sponsorship__type">{t(TYPE_KEYS[c.type])}</span>
              <span className="sponsorship__description">{c.description}</span>
              <span>
                {c.estimated_value_minor !== null
                  ? formatAmount(c.estimated_value_minor, currency)
                  : '–'}
              </span>
              <span className={`sponsorship__status sponsorship__status--${c.status}`}>
                {t(STATUS_KEYS[c.status])}
                {c.received_at ? ` ${c.received_at}` : ''}
              </span>
              {!readOnly && (
                <span className="sponsorship__actions">
                  <button
                    type="button"
                    className="button button--link"
                    onClick={() => setEditing(c.id)}
                  >
                    {t('sponsorship.edit')}
                  </button>
                  <button
                    type="button"
                    className="button button--link"
                    onClick={() =>
                      void run(() => deleteContribution(organization.slug, dealId, c.id)).catch(
                        () => undefined,
                      )
                    }
                  >
                    {t('sponsorship.remove')}
                  </button>
                </span>
              )}
            </li>
          ),
        )}
      </ul>
      {rows.length > 0 && (
        <p className="sponsorship__total">
          {t('sponsorship.total', {
            total: formatAmount(total, currency),
            received: formatAmount(received, currency),
          })}
        </p>
      )}
      {!readOnly &&
        (editing === 'new' ? (
          <ContributionForm
            onCancel={() => setEditing(null)}
            onSave={async (body) => {
              await run(() => createContribution(organization.slug, dealId, body));
              setEditing(null);
            }}
          />
        ) : (
          <button type="button" className="button" onClick={() => setEditing('new')}>
            {t('sponsorship.addContribution')}
          </button>
        ))}
    </section>
  );
}

function ContributionForm({
  initial,
  onSave,
  onCancel,
}: {
  initial?: Contribution;
  onSave: (body: ContributionInput) => Promise<void>;
  onCancel: () => void;
}) {
  const { t } = useTranslation();
  const ids = {
    type: useId(),
    description: useId(),
    value: useId(),
    status: useId(),
    received: useId(),
  };
  const [type, setType] = useState<ContributionType>(initial?.type ?? 'money');
  const [description, setDescription] = useState(initial?.description ?? '');
  const [value, setValue] = useState(amountInput(initial?.estimated_value_minor ?? null));
  const [status, setStatus] = useState(initial?.status ?? 'promised');
  const [receivedAt, setReceivedAt] = useState(initial?.received_at ?? '');
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const parsed = value.trim() ? parseSwedishAmount(value) : null;
    if (value.trim() && parsed === null) {
      setError(t('deals.invalidAmount'));
      return;
    }
    if (!description.trim()) {
      setError(t('sponsorship.descriptionRequired'));
      return;
    }
    setError(null);
    setSaving(true);
    try {
      await onSave({
        type,
        description: description.trim(),
        estimated_value_minor: parsed,
        status,
        received_at: status === 'received' && receivedAt ? receivedAt : null,
      });
    } catch {
      // The toast says why; the form stays open.
    } finally {
      setSaving(false);
    }
  }

  return (
    <form className="sponsorship__form" onSubmit={submit} noValidate>
      <fieldset disabled={saving}>
        <label htmlFor={ids.type}>
          <span>{t('fields.deal_contribution.type.label')}</span>
          <select
            id={ids.type}
            value={type}
            onChange={(e) => setType(e.target.value as ContributionType)}
          >
            {CONTRIBUTION_TYPES.map((x) => (
              <option key={x} value={x}>
                {t(TYPE_KEYS[x])}
              </option>
            ))}
          </select>
        </label>
        <label htmlFor={ids.description}>
          <span>{t('fields.deal_contribution.description.label')}</span>
          <input
            id={ids.description}
            value={description}
            maxLength={500}
            onChange={(e) => setDescription(e.target.value)}
          />
        </label>
        <label htmlFor={ids.value}>
          <span>{t('fields.deal_contribution.estimated_value.label')}</span>
          <input
            id={ids.value}
            inputMode="decimal"
            value={value}
            onChange={(e) => setValue(e.target.value)}
          />
        </label>
        <label htmlFor={ids.status}>
          <span>{t('fields.deal_contribution.status.label')}</span>
          <select
            id={ids.status}
            value={status}
            onChange={(e) => setStatus(e.target.value as Contribution['status'])}
          >
            <option value="promised">{t(STATUS_KEYS.promised)}</option>
            <option value="received">{t(STATUS_KEYS.received)}</option>
          </select>
        </label>
        {status === 'received' && (
          <label htmlFor={ids.received}>
            <span>{t('fields.deal_contribution.received_at.label')}</span>
            <input
              id={ids.received}
              type="date"
              value={receivedAt}
              onChange={(e) => setReceivedAt(e.target.value)}
            />
          </label>
        )}
        {error && (
          <span className="company-form__error" role="alert">
            {error}
          </span>
        )}
        <div className="sponsorship__form-actions">
          <button type="submit" className="button button--primary">
            {t('companies.save')}
          </button>
          <button type="button" className="button" onClick={onCancel}>
            {t('companies.cancel')}
          </button>
        </div>
      </fieldset>
    </form>
  );
}
