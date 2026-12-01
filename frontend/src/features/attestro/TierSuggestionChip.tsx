import { useTranslation } from 'react-i18next';

import type { EntityField } from '@/api/meta';
import { suggestAttestroTier } from '@/lib/attestroTier';

import './attestro.css';

/**
 * "Förslag: 300 fakturor/mån" next to Uppskattad nivå (#48), from Fakturor/mån. It never
 * changes the field by itself: `Använd` is the user's own edit (`onUse`).
 */
export function TierSuggestionChip({
  field,
  values,
  onUse,
  disabled = false,
}: {
  field: EntityField;
  /** The record's (or the create form's) values by field name. */
  values: Record<string, unknown>;
  onUse: (value: string) => void;
  disabled?: boolean;
}) {
  const { t } = useTranslation();
  const hint = field.hint;
  if (!hint || hint.kind !== 'attestro_tier') return null;
  const volume = values[hint.source_field];
  const suggestion = suggestAttestroTier(
    typeof volume === 'number' ? volume : Number(volume) || null,
    hint,
  );
  if (!suggestion || suggestion === values[field.name]) return null;
  const option = field.options?.find((o) => o.value === suggestion);
  const label = option?.label ?? suggestion;
  return (
    <span className="tier-suggestion">
      <span>{t('attestro.suggestion', { tier: label })}</span>
      <button
        type="button"
        className="button button--link"
        disabled={disabled}
        onClick={() => onUse(suggestion)}
      >
        {t('attestro.use')}
      </button>
    </span>
  );
}
