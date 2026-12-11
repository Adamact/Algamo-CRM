import { useTranslation } from 'react-i18next';

import { SUBPROCESSORS } from '@/legal/documents';
import { LegalMarkdown } from '@/legal/LegalMarkdown';
import { useDocumentTitle } from '@/lib/useDocumentTitle';

import '@/pages/LoginPage.css';

/**
 * `/underbitraden` (#114), public: the sub-processor list from docs/legal/underbitraden.md,
 * built into the app. No session, no tenant data and no API call; nginx serves it through
 * the SPA fallback.
 */
export function SubprocessorsPage() {
  const { t } = useTranslation();
  useDocumentTitle(t('legal.subprocessors.title'));
  return (
    <main className="login">
      <div className="login__card login__card--wide">
        <p>
          {t('legal.subprocessors.version', {
            version: SUBPROCESSORS.version,
            date: SUBPROCESSORS.changedAt ?? '',
          })}
        </p>
        <LegalMarkdown body={SUBPROCESSORS.body} />
      </div>
    </main>
  );
}
