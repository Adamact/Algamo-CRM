import { useQuery } from '@tanstack/react-query';
import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { fetchAssignable } from '@/api/members';
import { type EntityField, fieldLabelText } from '@/api/meta';
import type { PersonCompany } from '@/api/people';
import { useTags } from '@/api/tags';
import { ContactCombobox } from '@/features/deals/ContactCombobox';
import { CompanyCombobox } from '@/features/people/CompanyCombobox';
import {
  type FilterItem,
  type FilterKind,
  isOperator,
  NO_VALUE,
  OPERATOR_KEYS,
  OPERATORS,
} from '@/lib/filters';
import { parseSwedishAmount } from '@/lib/money';
import { useOrg } from '@/org/useOrg';

interface FilterBarProps {
  fields: EntityField[];
  filters: FilterItem[];
  onChange: (filters: FilterItem[]) => void;
}

function opLabel(t: (key: string) => string, op: string): string {
  return isOperator(op) ? t(OPERATOR_KEYS[op]) : op;
}

/** "Fält: operator värde" for a chip. */
export function describeFilter(
  item: FilterItem,
  field: EntityField | undefined,
  t: (key: string, options?: Record<string, unknown>) => string,
): string {
  const name = field ? fieldLabelText(field, t) : item.field;
  const op = opLabel(t, item.op);
  if (NO_VALUE.has(item.op)) return `${name}: ${op}`;
  let value: string;
  if (item.label) value = item.label;
  else if (Array.isArray(item.value)) {
    value = item.value
      .map((v) => field?.options?.find((o) => o.value === v)?.label ?? String(v))
      .join(', ');
  } else if (item.op === 'last_days' || item.op === 'next_days') {
    value = t('recordTable.days', { count: Number(item.value) });
  } else if (field?.type === 'money_minor' && typeof item.value === 'number') {
    value = `${item.value / 100} kr`;
  } else value = String(item.value ?? '');
  return `${name}: ${op} ${value}`;
}

/** Filter: field → operator → value; each filter becomes a removable chip. */
export function FilterBar({ fields, filters, onChange }: FilterBarProps) {
  const { t } = useTranslation();
  const translate = t as unknown as (key: string, options?: Record<string, unknown>) => string;
  const [open, setOpen] = useState(false);
  const filterable = fields.filter((f) => f.filter_kind);

  return (
    <div className="record-table__filters">
      <ul className="record-table__chips" aria-label={t('recordTable.activeFilters')}>
        {filters.map((item, index) => (
          <li key={`${item.field}-${item.op}-${index}`} className="record-table__chip">
            <span>
              {describeFilter(
                item,
                fields.find((f) => f.name === item.field),
                translate,
              )}
            </span>
            <button
              type="button"
              aria-label={t('recordTable.removeFilter', {
                filter: describeFilter(
                  item,
                  fields.find((f) => f.name === item.field),
                  translate,
                ),
              })}
              onClick={() => onChange(filters.filter((_, i) => i !== index))}
            >
              ×
            </button>
          </li>
        ))}
      </ul>
      <div className="record-table__popover-anchor">
        <button
          type="button"
          className="button"
          aria-expanded={open}
          disabled={filterable.length === 0}
          onClick={() => setOpen((value) => !value)}
        >
          {t('recordTable.filter')}
        </button>
        {open && (
          <FilterPicker
            fields={filterable}
            onAdd={(item) => {
              onChange([...filters, item]);
              setOpen(false);
            }}
            onClose={() => setOpen(false)}
          />
        )}
      </div>
      {filters.length > 0 && (
        <button type="button" className="button button--link" onClick={() => onChange([])}>
          {t('recordTable.clearFilters')}
        </button>
      )}
    </div>
  );
}

function FilterPicker({
  fields,
  onAdd,
  onClose,
}: {
  fields: EntityField[];
  onAdd: (item: FilterItem) => void;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const ids = useId();
  const [fieldName, setFieldName] = useState(fields[0]?.name ?? '');
  const field = fields.find((f) => f.name === fieldName);
  const kind = (field?.filter_kind ?? 'text') as FilterKind;
  const operators = OPERATORS[kind];
  const [op, setOp] = useState<string>(operators[0] ?? 'is');
  const [value, setValue] = useState<unknown>(null);
  const [label, setLabel] = useState<string | undefined>(undefined);
  const operator = operators.includes(op) ? op : (operators[0] ?? 'is');
  const needsValue = !NO_VALUE.has(operator);

  function changeField(name: string) {
    setFieldName(name);
    const next = fields.find((f) => f.name === name);
    setOp(OPERATORS[(next?.filter_kind ?? 'text') as FilterKind][0] ?? 'is');
    setValue(null);
    setLabel(undefined);
  }

  const ready =
    !needsValue ||
    (Array.isArray(value)
      ? value.length > 0
      : value !== null && value !== undefined && value !== '');

  return (
    <div className="record-table__popover" role="dialog" aria-label={t('recordTable.addFilter')}>
      <label htmlFor={`${ids}-field`}>{t('recordTable.field')}</label>
      <select id={`${ids}-field`} value={fieldName} onChange={(e) => changeField(e.target.value)}>
        {fields.map((f) => (
          <option key={f.name} value={f.name}>
            {fieldLabelText(f, t as unknown as (key: string) => string)}
          </option>
        ))}
      </select>
      <label htmlFor={`${ids}-op`}>{t('recordTable.operator')}</label>
      <select
        id={`${ids}-op`}
        value={operator}
        onChange={(e) => {
          setOp(e.target.value);
          setValue(null);
        }}
      >
        {operators.map((o) => (
          <option key={o} value={o}>
            {isOperator(o) ? t(OPERATOR_KEYS[o]) : o}
          </option>
        ))}
      </select>
      {needsValue && field && (
        <ValueInput
          field={field}
          kind={kind}
          op={operator}
          value={value}
          onChange={(next, text) => {
            setValue(next);
            setLabel(text);
          }}
        />
      )}
      <div className="dialog__actions">
        <button type="button" className="button" onClick={onClose}>
          {t('companies.cancel')}
        </button>
        <button
          type="button"
          className="button button--primary"
          disabled={!ready}
          onClick={() =>
            onAdd({ field: fieldName, op: operator, ...(needsValue ? { value, label } : {}) })
          }
        >
          {t('recordTable.apply')}
        </button>
      </div>
    </div>
  );
}

function ValueInput({
  field,
  kind,
  op,
  value,
  onChange,
}: {
  field: EntityField;
  kind: FilterKind;
  op: string;
  value: unknown;
  onChange: (value: unknown, label?: string) => void;
}) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const id = useId();
  const tags = useTags();
  const members = useQuery({
    queryKey: ['org', organization.slug, 'members', 'assignable'],
    queryFn: () => fetchAssignable(organization.slug),
    enabled: kind === 'user',
  });
  const [company, setCompany] = useState<PersonCompany | null>(null);
  const [contact, setContact] = useState<{
    id: string;
    name: string | null;
    deleted: boolean;
  } | null>(null);
  const label = t('recordTable.value');

  if (kind === 'select' || kind === 'tags') {
    const choices =
      kind === 'tags'
        ? (tags.data ?? []).map((tag) => ({ value: tag.id, label: tag.name, inactive: false }))
        : [...(field.options ?? [])]
            .sort((a, b) => Number(b.is_active) - Number(a.is_active))
            .map((o) => ({
              value: o.value,
              label: o.label ?? (o.label_key ? t(o.label_key as never) : o.value),
              inactive: !o.is_active,
            }));
    const selected = Array.isArray(value) ? (value as string[]) : [];
    return (
      <fieldset className="record-table__choices">
        <legend>{label}</legend>
        {choices.map((choice) => (
          <label key={choice.value}>
            <input
              type="checkbox"
              checked={selected.includes(choice.value)}
              onChange={(event) => {
                const next = event.target.checked
                  ? [...selected, choice.value]
                  : selected.filter((v) => v !== choice.value);
                onChange(
                  next,
                  kind === 'tags'
                    ? choices
                        .filter((c) => next.includes(c.value))
                        .map((c) => c.label)
                        .join(', ')
                    : undefined,
                );
              }}
            />{' '}
            {choice.inactive
              ? t('recordTable.inactiveOption', { label: choice.label })
              : choice.label}
          </label>
        ))}
      </fieldset>
    );
  }
  if (kind === 'user') {
    return (
      <>
        <label htmlFor={id}>{label}</label>
        <select
          id={id}
          value={typeof value === 'string' ? value : ''}
          onChange={(e) =>
            onChange(
              e.target.value || null,
              members.data?.members.find((m) => m.id === e.target.value)?.name,
            )
          }
        >
          <option value="">{t('companies.noValue')}</option>
          {(members.data?.members ?? []).map((m) => (
            <option key={m.id} value={m.id}>
              {m.name}
            </option>
          ))}
        </select>
      </>
    );
  }
  if (kind === 'relation') {
    if (field.relation_to === 'person') {
      return (
        <ContactCombobox
          label={label}
          value={contact}
          companyId={null}
          onChange={(next) => {
            setContact(next);
            onChange(next?.id ?? null, next?.name ?? undefined);
          }}
        />
      );
    }
    return (
      <CompanyCombobox
        label={label}
        value={company}
        onChange={(next) => {
          setCompany(next);
          onChange(next?.id ?? null, next?.name);
        }}
      />
    );
  }
  if (kind === 'date') {
    if (op === 'last_days' || op === 'next_days') {
      return (
        <>
          <label htmlFor={id}>{t('recordTable.numberOfDays')}</label>
          <input
            id={id}
            type="number"
            min={0}
            max={3650}
            value={typeof value === 'number' ? value : ''}
            onChange={(e) => onChange(e.target.value === '' ? null : Number(e.target.value))}
          />
        </>
      );
    }
    return (
      <>
        <label htmlFor={id}>{label}</label>
        <input
          id={id}
          type="date"
          value={typeof value === 'string' ? value : ''}
          onChange={(e) => onChange(e.target.value || null)}
        />
      </>
    );
  }
  if (kind === 'number') {
    const money = field.type === 'money_minor';
    return (
      <>
        <label htmlFor={id}>{money ? t('recordTable.amountKr') : label}</label>
        <input
          id={id}
          inputMode="decimal"
          onChange={(e) => {
            const text = e.target.value;
            if (money) onChange(text.trim() ? parseSwedishAmount(text) : null);
            else onChange(text.trim() === '' || Number.isNaN(Number(text)) ? null : Number(text));
          }}
        />
      </>
    );
  }
  return (
    <>
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        type="text"
        value={typeof value === 'string' ? value : ''}
        onChange={(e) => onChange(e.target.value)}
      />
    </>
  );
}
