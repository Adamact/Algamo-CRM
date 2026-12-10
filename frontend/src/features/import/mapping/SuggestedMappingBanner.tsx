import { useTranslation } from 'react-i18next';

interface SuggestedMappingBannerProps {
  name: string;
  disabled: boolean;
  onUse: () => void;
  onDismiss: () => void;
}

/** "Den här filen liknar ”Mässlista”. Använd sparad mappning?" (#66). */
export function SuggestedMappingBanner({
  name,
  disabled,
  onUse,
  onDismiss,
}: SuggestedMappingBannerProps) {
  const { t } = useTranslation();
  return (
    <div
      className="import-map__suggestion"
      role="region"
      aria-label={t('imports.map.templates.suggestLabel')}
    >
      <p>{t('imports.map.templates.suggest', { name })}</p>
      <button type="button" className="button button--primary" disabled={disabled} onClick={onUse}>
        {t('imports.map.templates.use')}
      </button>
      <button type="button" className="button" onClick={onDismiss}>
        {t('imports.map.templates.dismiss')}
      </button>
    </div>
  );
}
