import { useTranslation } from 'react-i18next';

/** Placeholder bars while a page (or the session) loads. */
export function RouteSkeleton() {
  const { t } = useTranslation();
  return (
    <div className="skeleton" aria-busy="true" aria-live="polite">
      <span className="visually-hidden">{t('common.loading')}</span>
      <div className="skeleton__bar skeleton__bar--title" />
      <div className="skeleton__bar" />
      <div className="skeleton__bar" />
      <div className="skeleton__bar skeleton__bar--short" />
    </div>
  );
}
