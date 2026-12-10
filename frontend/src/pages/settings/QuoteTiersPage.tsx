import {
  type Announcements,
  closestCenter,
  DndContext,
  type DragEndEvent,
  KeyboardSensor,
  PointerSensor,
  useSensor,
  useSensors,
} from '@dnd-kit/core';
import {
  arrayMove,
  SortableContext,
  sortableKeyboardCoordinates,
  useSortable,
  verticalListSortingStrategy,
} from '@dnd-kit/sortable';
import { useQueries, useQueryClient } from '@tanstack/react-query';
import { GripVertical } from 'lucide-react';
import { type FormEvent, type ReactNode, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { usePipelines } from '@/api/deals';
import {
  createTier,
  deleteTier,
  type QuoteSettings,
  type QuoteTier,
  quotesKey,
  quoteSettingsKey,
  quoteTiersKey,
  reorderTiers,
  saveQuoteSettings,
  type TierInput,
  tierInUse,
  updateTier,
  useQuoteSettings,
  useQuoteTiers,
} from '@/api/quotes';
import { AmountInput, parseAmountInput } from '@/components/quotes/AmountInput';
import { PageHeader } from '@/components/shell/PageHeader';
import { RouteSkeleton } from '@/components/states/RouteSkeleton';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { type AmountInterval, amountInput, formatAmount } from '@/lib/money';
import { useOrg } from '@/org/useOrg';

import '@/components/quotes/quotes.css';
import '@/features/companies/companies.css';

// Arrow symbols for the reorder buttons (their names are in aria-label).
const UP = '↑';
const DOWN = '↓';

const PERIODS = {
  one_time: 'fields.quote_tier.billing_period.one_time',
  monthly: 'fields.quote_tier.billing_period.monthly',
  yearly: 'fields.quote_tier.billing_period.yearly',
} as const;

function isPeriod(value: string): value is AmountInterval {
  return Object.hasOwn(PERIODS, value);
}

/**
 * Inställningar → Offertnivåer (#120), owners and admins only (the section needs
 * `org.settings.update`): create, edit and reorder tiers (drag or the arrows); a tier
 * that quotes use offers "Inaktivera" only. Also the quote settings (validity, sent stage).
 */
export function QuoteTiersPage() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const slug = organization.slug;
  const queryClient = useQueryClient();
  const tiers = useQuoteTiers();
  const [editing, setEditing] = useState<string | 'new' | null>(null);
  const [error, setError] = useState<string | null>(null);
  const list = tiers.data ?? [];
  const usage = useQueries({
    queries: list.map((tier) => ({
      queryKey: [...quotesKey(slug), 'tier-in-use', tier.id],
      queryFn: () => tierInUse(slug, tier.id),
    })),
  });
  const inUse = new Map(list.map((tier, i) => [tier.id, usage[i]?.data]));
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 6 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );

  async function run(action: () => Promise<unknown>): Promise<boolean> {
    setError(null);
    try {
      await action();
      return true;
    } catch (caught) {
      setError(caught instanceof ApiError ? errorMessage(caught) : t('errors.generic'));
      return false;
    } finally {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: quoteTiersKey(slug) }),
        queryClient.invalidateQueries({ queryKey: quotesKey(slug) }),
      ]);
    }
  }

  function reorder(ids: string[]) {
    // At once on screen; the server's order replaces it.
    queryClient.setQueryData<{ tiers: QuoteTier[] }>(quoteTiersKey(slug), (data) =>
      data
        ? { tiers: ids.map((id) => data.tiers.find((x) => x.id === id)).filter((x) => !!x) }
        : data,
    );
    void run(() => reorderTiers(slug, ids));
  }

  function move(index: number, step: -1 | 1) {
    const target = index + step;
    if (target < 0 || target >= list.length) return;
    reorder(arrayMove(list, index, target).map((x) => x.id));
  }

  function onDragEnd({ active, over }: DragEndEvent) {
    if (!over || active.id === over.id) return;
    const from = list.findIndex((x) => x.id === active.id);
    const to = list.findIndex((x) => x.id === over.id);
    if (from < 0 || to < 0) return;
    reorder(arrayMove(list, from, to).map((x) => x.id));
  }

  const nameOf = (id: string | number) => list.find((x) => x.id === id)?.name ?? '';
  const positionOf = (id: string | number) => list.findIndex((x) => x.id === id) + 1;
  const announcements: Announcements = {
    onDragStart: ({ active }) => t('quotes.tiers.a11y.picked', { name: nameOf(active.id) }),
    onDragOver: ({ active, over }) =>
      over
        ? t('quotes.tiers.a11y.over', {
            name: nameOf(active.id),
            position: positionOf(over.id),
            count: list.length,
          })
        : t('quotes.tiers.a11y.cancelled', { name: nameOf(active.id) }),
    onDragEnd: ({ active, over }) =>
      over
        ? t('quotes.tiers.a11y.dropped', {
            name: nameOf(active.id),
            position: positionOf(over.id),
            count: list.length,
          })
        : t('quotes.tiers.a11y.cancelled', { name: nameOf(active.id) }),
    onDragCancel: ({ active }) => t('quotes.tiers.a11y.cancelled', { name: nameOf(active.id) }),
  };

  return (
    <>
      <PageHeader title={t('settings.sections.quoteTiers')} />
      <p className="settings-form__hint">{t('quotes.tiers.intro')}</p>
      {tiers.isPending ? (
        <RouteSkeleton />
      ) : (
        <DndContext
          sensors={sensors}
          collisionDetection={closestCenter}
          onDragEnd={onDragEnd}
          accessibility={{
            announcements,
            screenReaderInstructions: { draggable: t('quotes.tiers.a11y.instructions') },
          }}
        >
          <SortableContext items={list.map((x) => x.id)} strategy={verticalListSortingStrategy}>
            {list.length === 0 && <p>{t('quotes.tiers.empty')}</p>}
            <ul className="quote-tiers" aria-label={t('settings.sections.quoteTiers')}>
              {list.map((tier, index) =>
                editing === tier.id ? (
                  <li key={tier.id}>
                    <TierForm
                      initial={tier}
                      onCancel={() => setEditing(null)}
                      onSave={async (body) => {
                        if (await run(() => updateTier(slug, tier.id, body))) setEditing(null);
                      }}
                    />
                  </li>
                ) : (
                  <SortableTier key={tier.id} tier={tier} used={inUse.get(tier.id) === true}>
                    <span className="quote-tiers__actions">
                      <button
                        type="button"
                        className="button button--link"
                        aria-label={t('quotes.tiers.moveUp', { name: tier.name })}
                        disabled={index === 0}
                        onClick={() => move(index, -1)}
                      >
                        {UP}
                      </button>
                      <button
                        type="button"
                        className="button button--link"
                        aria-label={t('quotes.tiers.moveDown', { name: tier.name })}
                        disabled={index === list.length - 1}
                        onClick={() => move(index, 1)}
                      >
                        {DOWN}
                      </button>
                      <button
                        type="button"
                        className="button button--link"
                        onClick={() => setEditing(tier.id)}
                      >
                        {t('quotes.tiers.edit')}
                      </button>
                      <button
                        type="button"
                        className="button button--link"
                        onClick={() =>
                          void run(() => updateTier(slug, tier.id, { is_active: !tier.is_active }))
                        }
                      >
                        {tier.is_active ? t('quotes.tiers.deactivate') : t('quotes.tiers.activate')}
                      </button>
                      {/* A tier that quotes use is only deactivated, never deleted. */}
                      {inUse.get(tier.id) === false && (
                        <button
                          type="button"
                          className="button button--link"
                          onClick={() => void run(() => deleteTier(slug, tier.id))}
                        >
                          {t('quotes.tiers.remove')}
                        </button>
                      )}
                    </span>
                  </SortableTier>
                ),
              )}
            </ul>
          </SortableContext>
        </DndContext>
      )}
      {error && (
        <p className="settings-form__error" role="alert">
          {error}
        </p>
      )}
      {editing === 'new' ? (
        <TierForm
          onCancel={() => setEditing(null)}
          onSave={async (body) => {
            if (await run(() => createTier(slug, body))) setEditing(null);
          }}
        />
      ) : (
        <button type="button" className="button button--primary" onClick={() => setEditing('new')}>
          {t('quotes.tiers.new')}
        </button>
      )}
      <QuoteSettingsForm />
    </>
  );
}

function SortableTier({
  tier,
  used,
  children,
}: {
  tier: QuoteTier;
  used: boolean;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({
    id: tier.id,
    attributes: { roleDescription: t('quotes.tiers.a11y.roleDescription') },
  });
  const terms = [
    tier.default_amount_minor !== null
      ? formatAmount(tier.default_amount_minor, tier.currency, tier.billing_period)
      : null,
    tier.invoice_quota_per_month !== null
      ? t('quotes.tiers.invoiceQuota', { count: tier.invoice_quota_per_month })
      : null,
    tier.binding_months !== null ? t('quotes.tiers.binding', { count: tier.binding_months }) : null,
  ].filter(Boolean);

  return (
    <li
      ref={setNodeRef}
      className="quote-tiers__item"
      style={{
        transform: transform ? `translate3d(0, ${transform.y}px, 0)` : undefined,
        transition,
        opacity: isDragging ? 0.6 : undefined,
      }}
    >
      <div className="quote-tiers__main">
        <button
          type="button"
          className="icon-button quote-tiers__handle"
          aria-label={t('quotes.tiers.drag', { name: tier.name })}
          {...attributes}
          {...listeners}
        >
          <GripVertical aria-hidden="true" size={16} />
        </button>
        <div>
          <strong>{tier.is_active ? tier.name : t('quotes.inactive', { name: tier.name })}</strong>
          {terms.length > 0 && <div className="quote-tiers__muted">{terms.join(' · ')}</div>}
          {tier.description && <div className="quote-tiers__muted">{tier.description}</div>}
          {used && <div className="quote-tiers__muted">{t('quotes.tiers.inUse')}</div>}
        </div>
      </div>
      {children}
    </li>
  );
}

function parseCount(text: string): number | null | undefined {
  const trimmed = text.trim();
  if (!trimmed) return null;
  return /^\d{1,10}$/.test(trimmed) ? Number(trimmed) : undefined;
}

function TierForm({
  initial,
  onSave,
  onCancel,
}: {
  initial?: QuoteTier;
  onSave: (body: TierInput) => Promise<void>;
  onCancel: () => void;
}) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const base = useId();
  const id = (field: string) => `${base}-${field}`;
  const [name, setName] = useState(initial?.name ?? '');
  const [description, setDescription] = useState(initial?.description ?? '');
  const [amount, setAmount] = useState(amountInput(initial?.default_amount_minor ?? null));
  const [currency, setCurrency] = useState(initial?.currency ?? organization.currency);
  const [period, setPeriod] = useState<AmountInterval>(initial?.billing_period ?? 'monthly');
  const [quota, setQuota] = useState(
    initial?.invoice_quota_per_month == null ? '' : String(initial.invoice_quota_per_month),
  );
  const [binding, setBinding] = useState(
    initial?.binding_months == null ? '' : String(initial.binding_months),
  );
  const [submitted, setSubmitted] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSubmitted(true);
    const parsed = parseAmountInput(amount);
    const quotaValue = parseCount(quota);
    const bindingValue = parseCount(binding);
    if (!name.trim()) return setError(t('quotes.tiers.nameRequired'));
    if (!parsed.ok) return setError(null);
    if (!/^[A-Za-z]{3}$/.test(currency.trim())) return setError(t('quotes.errors.currency'));
    if (quotaValue === undefined || bindingValue === undefined) {
      return setError(t('quotes.errors.wholeNumber'));
    }
    setError(null);
    await onSave({
      name: name.trim(),
      description: description.trim() || null,
      default_amount_minor: parsed.minor,
      currency: currency.trim().toUpperCase(),
      billing_period: period,
      invoice_quota_per_month: quotaValue,
      binding_months: bindingValue,
    });
  }

  return (
    <form className="company-form quote-tiers__item" onSubmit={(e) => void submit(e)} noValidate>
      <div className="company-form__grid">
        <div className="company-form__field">
          <label htmlFor={id('name')}>{t('fields.quote_tier.name.label')}</label>
          <input
            id={id('name')}
            maxLength={100}
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
        </div>
        <div className="company-form__field">
          <label htmlFor={id('amount')}>{t('fields.quote_tier.default_amount.label')}</label>
          <AmountInput id={id('amount')} value={amount} onChange={setAmount} validate={submitted} />
        </div>
        <div className="company-form__field">
          <label htmlFor={id('currency')}>{t('fields.quote_tier.currency.label')}</label>
          <input
            id={id('currency')}
            maxLength={3}
            value={currency}
            onChange={(e) => setCurrency(e.target.value)}
          />
        </div>
        <div className="company-form__field">
          <label htmlFor={id('period')}>{t('fields.quote_tier.billing_period.label')}</label>
          <select
            id={id('period')}
            value={period}
            onChange={(e) => {
              if (isPeriod(e.target.value)) setPeriod(e.target.value);
            }}
          >
            <option value="one_time">{t(PERIODS.one_time)}</option>
            <option value="monthly">{t(PERIODS.monthly)}</option>
            <option value="yearly">{t(PERIODS.yearly)}</option>
          </select>
        </div>
        <div className="company-form__field">
          <label htmlFor={id('quota')}>{t('fields.quote_tier.invoice_quota.label')}</label>
          <input
            id={id('quota')}
            inputMode="numeric"
            value={quota}
            onChange={(e) => setQuota(e.target.value)}
          />
        </div>
        <div className="company-form__field">
          <label htmlFor={id('binding')}>{t('fields.quote_tier.binding_months.label')}</label>
          <input
            id={id('binding')}
            inputMode="numeric"
            value={binding}
            onChange={(e) => setBinding(e.target.value)}
          />
        </div>
        <div className="company-form__field company-form__wide">
          <label htmlFor={id('description')}>{t('fields.quote_tier.description.label')}</label>
          <input
            id={id('description')}
            maxLength={2000}
            value={description}
            onChange={(e) => setDescription(e.target.value)}
          />
        </div>
      </div>
      {error && (
        <span className="company-form__error" role="alert">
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

/**
 * "Offerten gäller i", "Steg för skickad offert" and the expiry reminder's working days
 * (#121): the `quotes` settings section.
 */
function QuoteSettingsForm() {
  const { organization } = useOrg();
  const settings = useQuoteSettings();
  if (!settings.data) return null;
  return <QuoteSettingsFields initial={settings.data} slug={organization.slug} />;
}

function QuoteSettingsFields({ initial, slug }: { initial: QuoteSettings; slug: string }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const pipelines = usePipelines();
  const base = useId();
  const [days, setDays] = useState(String(initial.default_validity_days));
  const [stageId, setStageId] = useState(initial.sent_stage_id ?? '');
  const [reminder, setReminder] = useState(String(initial.expiry_reminder_working_days));
  const [status, setStatus] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const openStages = (pipelines.data ?? []).flatMap((pipeline) =>
    pipeline.stages
      .filter((stage) => stage.category === 'open')
      .map((stage) => ({
        id: stage.id,
        label: (pipelines.data?.length ?? 0) > 1 ? `${pipeline.name} · ${stage.name}` : stage.name,
      })),
  );

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setStatus(null);
    const value = Number(days);
    if (!Number.isInteger(value) || value < 1 || value > 365) {
      setError(t('quotes.settings.validityInvalid'));
      return;
    }
    const reminderDays = Number(reminder);
    if (!Number.isInteger(reminderDays) || reminderDays < 0 || reminderDays > 30) {
      setError(t('quotes.settings.reminderInvalid'));
      return;
    }
    setError(null);
    try {
      const saved = await saveQuoteSettings(slug, {
        default_validity_days: value,
        sent_stage_id: stageId || null,
        expiry_reminder_working_days: reminderDays,
      });
      queryClient.setQueryData(quoteSettingsKey(slug), saved);
      setStatus(t('settings.saved'));
    } catch (caught) {
      setError(caught instanceof ApiError ? errorMessage(caught) : t('errors.generic'));
    }
  }

  return (
    <form
      className="settings-form settings-form__section"
      onSubmit={(e) => void submit(e)}
      noValidate
    >
      <h2>{t('quotes.settings.heading')}</h2>
      <label className="settings-form__field" htmlFor={`${base}-days`}>
        <span>{t('quotes.settings.validityDays')}</span>
        <input
          id={`${base}-days`}
          type="number"
          min={1}
          max={365}
          value={days}
          onChange={(e) => setDays(e.target.value)}
        />
      </label>
      <label className="settings-form__field" htmlFor={`${base}-stage`}>
        <span>{t('quotes.settings.sentStage')}</span>
        <select id={`${base}-stage`} value={stageId} onChange={(e) => setStageId(e.target.value)}>
          <option value="">{t('quotes.settings.sentStageDefault')}</option>
          {openStages.map((stage) => (
            <option key={stage.id} value={stage.id}>
              {stage.label}
            </option>
          ))}
        </select>
      </label>
      <label className="settings-form__field" htmlFor={`${base}-reminder`}>
        <span>{t('quotes.settings.reminderDays')}</span>
        <input
          id={`${base}-reminder`}
          type="number"
          min={0}
          max={30}
          value={reminder}
          aria-describedby={`${base}-reminder-hint`}
          onChange={(e) => setReminder(e.target.value)}
        />
      </label>
      <span id={`${base}-reminder-hint`} className="settings-form__hint">
        {t('quotes.settings.reminderHint')}
      </span>
      {error && (
        <span className="settings-form__error" role="alert">
          {error}
        </span>
      )}
      <div className="settings-form__actions">
        <button type="submit" className="button button--primary">
          {t('settings.save')}
        </button>
        {status && (
          <span className="settings-form__status" role="status">
            {status}
          </span>
        )}
      </div>
    </form>
  );
}
