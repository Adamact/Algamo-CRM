import { useTranslation } from 'react-i18next';

import type { ImportTargets } from '@/api/imports';
import type { SheetData } from '@/features/import/parse/types';

import { type ColumnTarget, IGNORE, targetId } from './autoMap';
import { type ColumnStatus, STATUS_LABELS, targetLabel } from './labels';
import { canAddOption } from './createOption';
import { OwnerMappingPanel } from './OwnerMappingPanel';
import {
  columnTexts,
  distinctValues,
  type OwnerChoice,
  type SourceMapping,
  targetField,
  type ValueChoice,
  withDefaults,
} from './sourceMapping';
import { TargetSelect } from './TargetSelect';
import { ValueMappingPanel } from './ValueMappingPanel';

const SAMPLES = 3;

function samples(data: SheetData, column: number): string[] {
  return columnTexts(data, column)
    .map((text) => text.trim())
    .filter(Boolean)
    .slice(0, SAMPLES);
}

function statusOf(mapping: SourceMapping, column: number): ColumnStatus {
  if (mapping.columns[column]?.kind === 'ignore') return 'ignored';
  return mapping.manual[column] ? 'manual' : 'auto';
}

interface SourceMappingTabProps {
  idPrefix: string;
  sourceName: string;
  data: SheetData;
  mapping: SourceMapping;
  targets: ImportTargets;
  readOnly: boolean;
  onChange: (mapping: SourceMapping) => void;
  /** Org admins: create a custom field or an option from here. */
  onCreateField?: (column: number) => void;
  onCreateOption?: (column: number, value: string) => void;
}

/** One source's columns: header, three sample values, the target and its status. */
export function SourceMappingTab({
  idPrefix,
  sourceName,
  data,
  mapping,
  targets,
  readOnly,
  onChange,
  onCreateField,
  onCreateOption,
}: SourceMappingTabProps) {
  const { t } = useTranslation();
  const other = { note: t('imports.map.note'), ignore: t('imports.map.ignore') };

  function header(column: number): string {
    return mapping.headers[column] || t('imports.map.noHeader', { number: column + 1 });
  }

  function setTarget(column: number, target: ColumnTarget) {
    const columns = mapping.columns.map((current, index) => (index === column ? target : current));
    const manual = mapping.manual.map((current, index) => (index === column ? true : current));
    const values = { ...mapping.values };
    delete values[column];
    onChange(withDefaults({ ...mapping, columns, manual, values }, data, targets));
  }

  function setValue(column: number, value: string, choice: ValueChoice) {
    const values = { ...mapping.values, [column]: { ...mapping.values[column], [value]: choice } };
    onChange({ ...mapping, values });
  }

  function setOwner(value: string, choice: OwnerChoice) {
    onChange({ ...mapping, owners: { ...mapping.owners, [value]: choice } });
  }

  const ownerValues = new Map<string, number>();
  mapping.columns.forEach((target, column) => {
    if (target.kind !== 'field' || target.field !== 'owner') return;
    for (const [value, count] of distinctValues(data, column)) {
      ownerValues.set(value, (ownerValues.get(value) ?? 0) + count);
    }
  });

  return (
    <div className="import-map">
      <table className="import-map__table">
        <caption className="visually-hidden">
          {t('imports.map.columnsLabel', { source: sourceName })}
        </caption>
        <thead>
          <tr>
            <th scope="col">{t('imports.map.table.column')}</th>
            <th scope="col">{t('imports.map.table.samples')}</th>
            <th scope="col">{t('imports.map.table.target')}</th>
            <th scope="col">{t('imports.map.table.status')}</th>
          </tr>
        </thead>
        <tbody>
          {data.headers.map((_, column) => {
            const status = statusOf(mapping, column);
            const shown = samples(data, column);
            return (
              <tr key={column}>
                <th scope="row">{header(column)}</th>
                <td className="import-map__samples">
                  {shown.length > 0 ? shown.join(', ') : t('imports.map.empty')}
                </td>
                <td>
                  <TargetSelect
                    id={`${idPrefix}-target-${column}`}
                    label={t('imports.map.targetLabel', { header: header(column) })}
                    value={mapping.columns[column] ?? IGNORE}
                    targets={targets}
                    disabled={readOnly}
                    onChange={(target) => setTarget(column, target)}
                    onCreate={onCreateField && (() => onCreateField(column))}
                  />
                </td>
                <td>
                  <span className={`import-map__status import-map__status--${status}`}>
                    {t(STATUS_LABELS[status])}
                  </span>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {mapping.columns.map((target, column) => {
        const field = targetField(targets, target);
        const choices = mapping.values[column];
        if (!field || field.type !== 'select' || !choices) return null;
        return (
          <ValueMappingPanel
            key={`${column}-${targetId(target)}`}
            header={header(column)}
            targetName={targetLabel(targets, target, t, other)}
            field={field}
            distinct={distinctValues(data, column)}
            choices={choices}
            disabled={readOnly}
            onChange={(value, choice) => setValue(column, value, choice)}
            onCreateOption={
              onCreateOption && canAddOption(target)
                ? (value) => onCreateOption(column, value)
                : undefined
            }
          />
        );
      })}
      {ownerValues.size > 0 && (
        <OwnerMappingPanel
          distinct={[...ownerValues].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0], 'sv'))}
          members={targets.members}
          choices={mapping.owners}
          disabled={readOnly}
          onChange={setOwner}
        />
      )}
    </div>
  );
}
