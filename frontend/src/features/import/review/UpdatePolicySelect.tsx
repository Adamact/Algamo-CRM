import { useId } from 'react';
import { useTranslation } from 'react-i18next';

import type { ImportBatchOptions, UpdatePolicy } from '@/api/imports';

export type PlanOptions = Pick<
  ImportBatchOptions,
  'update_policy' | 'create_missing_companies' | 'restore_deleted'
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
  onChange: (options: PlanOptions) => void;
}

/**
 * The batch's options at the top of "Granska" (#59): how an import changes existing
 * records, and whether it creates missing companies and restores records from the
 * Papperskorg. Each change plans the batch again.
 */
export function UpdatePolicySelect({ options, disabled, onChange }: UpdatePolicySelectProps) {
  const { t } = useTranslation();
  const name = useId();
  const helpId = useId();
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
    </fieldset>
  );
}
