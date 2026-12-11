import { useId } from 'react';
import { useTranslation } from 'react-i18next';

import type { ImportTargetField, ImportTargetOption } from '@/api/imports';
import { formatCount } from '@/lib/format';

import { normalizeHeader } from './fold';
import { MAX_DISTINCT_VALUES, type ValueChoice } from './sourceMapping';

function encode(choice: ValueChoice | undefined): string {
  if (!choice || choice.kind === 'empty') return 'empty';
  return choice.kind === 'note' ? 'note' : `option:${choice.value}`;
}

function decode(value: string): ValueChoice {
  if (value === 'note') return { kind: 'note' };
  if (value.startsWith('option:')) return { kind: 'option', value: value.slice(7) };
  return { kind: 'empty' };
}

/** Options grouped by pipeline (Steg), or one ungrouped list. */
function grouped(options: readonly ImportTargetOption[]): [string | null, ImportTargetOption[]][] {
  const groups = new Map<string | null, ImportTargetOption[]>();
  for (const option of options) {
    const group = option.group ?? null;
    groups.set(group, [...(groups.get(group) ?? []), option]);
  }
  return [...groups];
}

interface ValueMappingPanelProps {
  header: string;
  targetName: string;
  field: ImportTargetField;
  distinct: [string, number][];
  choices: Record<string, ValueChoice>;
  disabled: boolean;
  onChange: (value: string, choice: ValueChoice) => void;
  /** Org admins, for option fields (not Steg): "+ Skapa alternativet ”X”". */
  onCreateOption?: (value: string) => void;
}

/** A select column's distinct values, each mapped to an option, left empty or noted. */
export function ValueMappingPanel({
  header,
  targetName,
  field,
  distinct,
  choices,
  disabled,
  onChange,
  onCreateOption,
}: ValueMappingPanelProps) {
  const { t } = useTranslation();
  const headingId = useId();
  const shown = distinct.slice(0, MAX_DISTINCT_VALUES);
  const options = grouped(field.options ?? []);
  const labels = new Set((field.options ?? []).map((option) => normalizeHeader(option.label)));
  return (
    <section className="import-values" aria-labelledby={headingId}>
      <h3 id={headingId}>{t('imports.map.values.heading', { header, target: targetName })}</h3>
      {distinct.length > MAX_DISTINCT_VALUES && (
        <p className="import-map__warning" role="status">
          {t('imports.map.values.tooMany', { count: MAX_DISTINCT_VALUES })}
        </p>
      )}
      <table className="import-map__table">
        <thead>
          <tr>
            <th scope="col">{t('imports.map.values.value')}</th>
            <th scope="col">{t('imports.map.values.count')}</th>
            <th scope="col">{t('imports.map.values.choice')}</th>
          </tr>
        </thead>
        <tbody>
          {shown.map(([value, count]) => (
            <tr key={value}>
              <th scope="row">{value}</th>
              <td>{formatCount(count)}</td>
              <td>
                <select
                  aria-label={t('imports.map.values.choiceLabel', { value })}
                  value={encode(choices[value])}
                  disabled={disabled}
                  onChange={(event) => {
                    if (event.target.value === 'create') onCreateOption?.(value);
                    else onChange(value, decode(event.target.value));
                  }}
                >
                  {options.map(([group, items]) => {
                    const list = items.map((option) => (
                      <option key={option.value} value={`option:${option.value}`}>
                        {option.label}
                      </option>
                    ));
                    return group ? (
                      <optgroup key={group} label={group}>
                        {list}
                      </optgroup>
                    ) : (
                      list
                    );
                  })}
                  <option value="empty">{t('imports.map.values.empty')}</option>
                  <option value="note">{t('imports.map.values.note')}</option>
                  {onCreateOption && !labels.has(normalizeHeader(value)) && (
                    <option value="create">{t('imports.map.values.create', { value })}</option>
                  )}
                </select>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
