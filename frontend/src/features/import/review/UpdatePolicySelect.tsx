import { useId } from 'react';
import { useTranslation } from 'react-i18next';

import type { ImportBatchOptions, ImportTargetOption, UpdatePolicy } from '@/api/imports';

export type PlanOptions = Pick<
  ImportBatchOptions,
  'update_policy' | 'create_missing_companies' | 'restore_deleted' | 'new_company_lead_source'
>;

const POLICIES: readonly {
  value: UpdatePolicy;
  label: 'imports.review.plan.fillEmpty' | 'imports.review.plan.overwrite';
}[] = [
  { value: 'fill_empty', label: 'imports.review.plan.fillEmpty' },
  { value: 'overwrite', label: 'imports.review.plan.overwrite' },
];

interface UpdatePolicySelectProps {
  options: ImportBatchOptions | undefined;
  disabled: boolean;
  /** The organization's Leadkälla options, when the import can create companies. */
  leadSources?: ImportTargetOption[];
  onChange: (options: PlanOptions) => void;
}

/**
 * The batch's options at the top of "Granska" (#59): how an import changes existing
 * records, and whether it creates missing companies and restores records from the
 * Papperskorg. Each change plans the batch again.
 */
export function UpdatePolicySelect({
  options,
  disabled,
  leadSources,
  onChange,
}: UpdatePolicySelectProps) {
  const { t } = useTranslation();
  const name = useId();
  const helpId = useId();
  const leadSourceId = useId();
  const leadSourceHelpId = useId();
  const leadSource = options?.new_company_lead_source ?? '';
  const policy = options?.update_policy ?? 'fill_empty';
  const createMissing = options?.create_missing_companies !== false;
  const restoreDeleted = options?.restore_deleted !== false;

  return (
    <fieldset className="import-plan__options" aria-describedby={helpId} disabled={disabled}>
      <legend>{t('imports.review.plan.options')}</legend>
      <div className="import-plan__policies">
        {POLICIES.map((item) => (
          <label key={item.value}>
            <input
              type="radio"
              name={name}
              value={item.value}
              checked={policy === item.value}
              onChange={() => onChange({ update_policy: item.value })}
            />{' '}
            {t(item.label)}
          </label>
        ))}
      </div>
      <p id={helpId} className="import-plan__help">
        {t('imports.review.plan.policyHelp')}
      </p>
      <label>
        <input
          type="checkbox"
          checked={createMissing}
          onChange={(event) => onChange({ create_missing_companies: event.target.checked })}
        />{' '}
        {t('imports.review.plan.createMissing')}
      </label>
      <label>
        <input
          type="checkbox"
          checked={restoreDeleted}
          onChange={(event) => onChange({ restore_deleted: event.target.checked })}
        />{' '}
        {t('imports.review.plan.restoreDeleted')}
      </label>
      {leadSources && (
        <div className="import-plan__lead-source">
          <label htmlFor={leadSourceId}>{t('imports.review.plan.leadSource')}</label>{' '}
          <select
            id={leadSourceId}
            aria-describedby={leadSourceHelpId}
            value={leadSource}
            onChange={(event) => onChange({ new_company_lead_source: event.target.value })}
          >
            <option value="">{t('imports.review.plan.leadSourceNone')}</option>
            {leadSources.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
          <p id={leadSourceHelpId} className="import-plan__help">
            {t('imports.review.plan.leadSourceHelp')}
          </p>
        </div>
      )}
    </fieldset>
  );
}
