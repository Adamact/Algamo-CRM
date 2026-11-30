import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import { useDocumentTitle } from '@/lib/useDocumentTitle';

/** Unknown routes inside the shell. */
export function NotFoundPage() {
  const { t } = useTranslation();
  useDocumentTitle(t('errors.notFound'));
  return (
    <section className="state">
      <h1>{t('errors.notFound')}</h1>
      <Link to="/" className="button">
        {t('errors.backHome')}
      </Link>
    </section>
  );
}
