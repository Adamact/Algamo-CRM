import { useQuery } from '@tanstack/react-query';
import { type FormEvent, type ReactNode, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { type Deal, type DealLink, type DealValues, usePipelines } from '@/api/deals';
import { fetchAssignable } from '@/api/members';
import type { PersonCompany } from '@/api/people';
import { MemberPicker } from '@/components/members/MemberPicker';
import type { OwnerInfo } from '@/components/members/OwnerCell';
import { CompanyCombobox } from '@/features/people/CompanyCombobox';
import i18n from '@/i18n';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { usePackages } from '@/api/sponsorship';
import { isSeason } from '@/features/sponsorship/SponsorshipTab';
import { type AmountInterval, amountInput, parseSwedishAmount } from '@/lib/money';
import { useSession } from '@/lib/session';
import { usePermission } from '@/org/usePermission';
import { useOrg } from '@/org/useOrg';

import { ContactCombobox } from './ContactCombobox';
import { LostReasonDialog } from './LostReasonDialog';
import '@/features/companies/companies.css';
import '@/features/people/people.css';

interface DealFormProps {
  deal?: Deal;
  /** Prefill for "Ny affär" on a company or contact page (#39). */
  prefill?: { company?: PersonCompany; contact?: DealLink };
  busy: boolean;
  error: unknown;
  onSubmit: (values: DealValues) => void;
  onCancel: () => void;
  extraActions?: ReactNode;
}

const INTERVALS = {
  one_time: 'fields.deal.amount_interval.one_time',
  monthly: 'fields.deal.amount_interval.monthly',
  yearly: 'fields.deal.amount_interval.yearly',
} as const;

function isInterval(value: string): value is AmountInterval {
  return Object.hasOwn(INTERVALS, value);
}

function serverMessage(error: unknown): { field: string | null; text: string } | null {
  if (!(error instanceof ApiError)) return null;
  const field = typeof error.details.field === 'string' ? error.details.field : null;
  if (error.code === 'invalid_field') {
    if (field === 'amount' || field === 'amount_minor') {
      return { field: 'amount', text: i18n.t('deals.invalidAmount') };
    }
    return { field, text: i18n.t('companies.errors.invalid') };
  }
  if (error.code === 'owner_not_assignable') {
    return { field: 'owner_user_id', text: i18n.t('companies.errors.owner') };
  }
  return { field: null, text: errorMessage(error) };
}

/** Create and edit a deal (#37). Läsare see it read-only. */
export function DealForm({
  deal,
  prefill,
  busy,
  error,
  onSubmit,
  onCancel,
  extraActions,
}: DealFormProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const canEdit = usePermission('records.write');
  const session = useSession();
  const pipelines = usePipelines();
  const assignable = useQuery({
    queryKey: ['org', organization.slug, 'members', 'assignable'],
    queryFn: () => fetchAssignable(organization.slug),
    enabled: canEdit,
  });
  const ids = useId();
  const readOnly = !canEdit;

  const [name, setName] = useState(deal?.name ?? prefill?.company?.name ?? '');
  const [pipelineId, setPipelineId] = useState<string | null>(deal?.pipeline_id ?? null);
  const [stageId, setStageId] = useState<string | null>(deal?.stage_id ?? null);
  const [company, setCompany] = useState<PersonCompany | null>(
    deal?.company ?? prefill?.company ?? null,
  );
  const [contact, setContact] = useState<DealLink | null>(
    deal?.primary_contact ?? prefill?.contact ?? null,
  );
  const [amount, setAmount] = useState(amountInput(deal?.amount_minor ?? null));
  const [amountInvalid, setAmountInvalid] = useState(false);
  const [interval, setInterval] = useState<AmountInterval>(deal?.amount_interval ?? 'one_time');
  const [currency, setCurrency] = useState(deal?.currency ?? '');
  const [closeDate, setCloseDate] = useState(deal?.expected_close_date ?? '');
  const [probability, setProbability] = useState(
    deal?.probability === null || deal?.probability === undefined ? '' : String(deal.probability),
  );
  const [ownerId, setOwnerId] = useState<string | null>(
    deal ? deal.owner_user_id : (session.data?.user.id ?? null),
  );
  const [description, setDescription] = useState(deal?.description ?? '');
  const [askLostReason, setAskLostReason] = useState<DealValues | null>(null);
  // Sponsorship pipelines (#49): Paket and Säsong; contributions decide the amount.
  const [packageId, setPackageId] = useState<string>(deal?.sponsorship_package_id ?? '');
  const [season, setSeason] = useState(deal?.season ?? '');
  const amountLocked = (deal?.contribution_count ?? 0) > 0;

  const list = pipelines.data ?? [];
  const pipeline =
    list.find((p) => p.id === pipelineId) ?? list.find((p) => p.is_default) ?? list[0];
  const stages = pipeline?.stages ?? [];
  const sponsorship = pipeline?.kind === 'sponsorship';
  const packages = usePackages(sponsorship);
  const seasonValid = isSeason(season);
  const stage = stages.find((s) => s.id === stageId) ?? stages.find((s) => s.category === 'open');
  const server = serverMessage(error);
  const fieldError = (field: string) => (server && server.field === field ? server.text : null);

  function chooseCompany(next: PersonCompany | null) {
    // The name follows the company while the user has not written their own.
    if (!name.trim() || name === company?.name) setName(next?.name ?? '');
    setCompany(next);
  }

  function values(lostReason: string | null): DealValues | null {
    const parsed = amount.trim() ? parseSwedishAmount(amount) : null;
    if (amount.trim() && parsed === null) {
      setAmountInvalid(true);
      return null;
    }
    const percent = probability.trim() === '' ? null : Number(probability);
    return {
      name: name.trim(),
      pipeline_id: pipeline?.id ?? null,
      stage_id: stage?.id ?? null,
      company_id: company?.id ?? null,
      primary_contact_id: contact?.id ?? null,
      amount_minor: parsed,
      currency: currency.trim() ? currency.trim().toUpperCase() : (pipeline?.currency ?? null),
      amount_interval: interval,
      expected_close_date: closeDate || null,
      probability: percent === null || Number.isNaN(percent) ? null : percent,
      owner_user_id: ownerId,
      lost_reason: lostReason,
      description: description.trim() || null,
      ...(sponsorship
        ? { sponsorship_package_id: packageId || null, season: season.trim() || null }
        : {}),
    };
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (sponsorship && !seasonValid) return;
    const next = values(deal?.lost_reason ?? null);
    if (!next) return;
    const movingToLost = stage?.category === 'lost' && stage.id !== deal?.stage_id;
    if (movingToLost) {
      setAskLostReason(next);
      return;
    }
    onSubmit(next);
  }

  const ownerInfo = ((): OwnerInfo | null => {
    if (!ownerId) return null;
    if (deal?.owner && deal.owner.id === ownerId) {
      return {
        id: ownerId,
        name: deal.owner.name,
        active: deal.owner.active,
        readOnly: deal.owner.read_only,
      };
    }
    const member = assignable.data?.members.find((m) => m.id === ownerId);
    const display =
      member?.name ?? (ownerId === session.data?.user.id ? session.data.user.display_name : '');
    return { id: ownerId, name: display, active: true, readOnly: false };
  })();

  const id = (field: string) => `${ids}-${field}`;
  const ownerError = fieldError('owner_user_id');
  const amountError = amountInvalid ? t('deals.invalidAmount') : fieldError('amount');

  return (
    <>
      <form className="company-form" onSubmit={submit} noValidate>
        <fieldset disabled={readOnly || busy} className="company-form__grid">
          <div className="company-form__field">
            <label htmlFor={id('name')}>{t('fields.deal.name.label')}</label>
            <input id={id('name')} value={name} onChange={(e) => setName(e.target.value)} />
          </div>
          {list.length > 1 && (
            <div className="company-form__field">
              <label htmlFor={id('pipeline')}>{t('fields.deal.pipeline.label')}</label>
              <select
                id={id('pipeline')}
                value={pipeline?.id ?? ''}
                onChange={(e) => {
                  setPipelineId(e.target.value);
                  setStageId(null);
                }}
              >
                {list.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </div>
          )}
          <div className="company-form__field">
            <label htmlFor={id('stage')}>{t('fields.deal.stage.label')}</label>
            <select
              id={id('stage')}
              value={stage?.id ?? ''}
              onChange={(e) => setStageId(e.target.value)}
            >
              {stages.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </select>
          </div>
          <CompanyCombobox
            label={t('fields.deal.company.label')}
            value={company}
            onChange={chooseCompany}
            disabled={readOnly}
          />
          <ContactCombobox
            label={t('fields.deal.primary_contact.label')}
            value={contact}
            onChange={setContact}
            companyId={company?.id ?? null}
            disabled={readOnly}
          />
          <div className="company-form__field">
            <label htmlFor={id('amount')}>{t('fields.deal.amount.label')}</label>
            <input
              id={id('amount')}
              inputMode="decimal"
              value={amount}
              readOnly={amountLocked}
              aria-describedby={amountLocked ? id('amount-hint') : undefined}
              aria-invalid={amountError ? true : undefined}
              onChange={(e) => {
                setAmount(e.target.value);
                setAmountInvalid(false);
              }}
              onBlur={() => {
                const parsed = amount.trim() ? parseSwedishAmount(amount) : null;
                if (amount.trim() && parsed === null) setAmountInvalid(true);
                else setAmount(amountInput(parsed));
              }}
            />
            {amountLocked && (
              <span id={id('amount-hint')} className="company-form__hint">
                {t('sponsorship.amountFromContributions')}
              </span>
            )}
            {amountError && <span className="company-form__error">{amountError}</span>}
          </div>
          <div className="company-form__field">
            <label htmlFor={id('interval')}>{t('fields.deal.amount_interval.label')}</label>
            <select
              id={id('interval')}
              value={interval}
              disabled={amountLocked}
              onChange={(e) => {
                if (isInterval(e.target.value)) setInterval(e.target.value);
              }}
            >
              <option value="one_time">{t(INTERVALS.one_time)}</option>
              <option value="monthly">{t(INTERVALS.monthly)}</option>
              <option value="yearly">{t(INTERVALS.yearly)}</option>
            </select>
          </div>
          {sponsorship && (
            <>
              <div className="company-form__field">
                <label htmlFor={id('package')}>{t('fields.deal.sponsorship_package.label')}</label>
                <select
                  id={id('package')}
                  value={packageId}
                  onChange={(e) => setPackageId(e.target.value)}
                >
                  <option value="">{t('sponsorship.noPackage')}</option>
                  {(packages.data ?? [])
                    .filter((p) => p.is_active || p.id === packageId)
                    .map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.is_active ? p.name : t('sponsorship.inactive', { name: p.name })}
                      </option>
                    ))}
                </select>
              </div>
              <div className="company-form__field">
                <label htmlFor={id('season')}>{t('fields.deal.season.label')}</label>
                <input
                  id={id('season')}
                  value={season}
                  placeholder={t('sponsorship.seasonPlaceholder')}
                  aria-invalid={!seasonValid}
                  onChange={(e) => setSeason(e.target.value)}
                />
                {!seasonValid && (
                  <span className="company-form__error">{t('sponsorship.invalidSeason')}</span>
                )}
              </div>
            </>
          )}
          <div className="company-form__field">
            <label htmlFor={id('currency')}>{t('fields.deal.currency.label')}</label>
            <input
              id={id('currency')}
              maxLength={3}
              placeholder={pipeline?.currency}
              value={currency}
              onChange={(e) => setCurrency(e.target.value)}
            />
          </div>
          <div className="company-form__field">
            <label htmlFor={id('close')}>{t('fields.deal.expected_close_date.label')}</label>
            <input
              id={id('close')}
              type="date"
              value={closeDate}
              onChange={(e) => setCloseDate(e.target.value)}
            />
          </div>
          <div className="company-form__field">
            <label htmlFor={id('probability')}>{t('fields.deal.probability.label')}</label>
            <input
              id={id('probability')}
              type="number"
              min={0}
              max={100}
              placeholder={
                stage?.probability === null || stage?.probability === undefined
                  ? ''
                  : String(stage.probability)
              }
              value={probability}
              onChange={(e) => setProbability(e.target.value)}
            />
          </div>
          <div className="company-form__field">
            <span className="company-form__label">{t('fields.deal.owner.label')}</span>
            <MemberPicker value={ownerInfo} onChange={setOwnerId} />
            {ownerError && <span className="company-form__error">{ownerError}</span>}
          </div>
          {deal?.lost_reason && (
            <p className="company-form__wide">
              {t('fields.deal.lost_reason.label')}: {deal.lost_reason}
            </p>
          )}
          <div className="company-form__field company-form__wide">
            <label htmlFor={id('description')}>{t('fields.deal.description.label')}</label>
            <textarea
              id={id('description')}
              rows={3}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
          </div>
        </fieldset>
        {server && server.field === null && (
          <p className="company-form__error" role="alert">
            {server.text}
          </p>
        )}
        <div className="dialog__actions">
          {extraActions}
          <button type="button" className="button" onClick={onCancel}>
            {readOnly ? t('companies.close') : t('companies.cancel')}
          </button>
          {!readOnly && (
            <button
              type="submit"
              className="button button--primary"
              disabled={busy || !name.trim()}
            >
              {deal ? t('companies.save') : t('deals.create')}
            </button>
          )}
        </div>
      </form>
      {askLostReason && (
        <LostReasonDialog
          onCancel={() => setAskLostReason(null)}
          onSave={(reason) => {
            const next = { ...askLostReason, lost_reason: reason };
            setAskLostReason(null);
            onSubmit(next);
          }}
        />
      )}
    </>
  );
}
