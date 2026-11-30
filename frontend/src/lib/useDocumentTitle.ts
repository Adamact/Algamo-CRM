import { useEffect } from 'react';
import { useTranslation } from 'react-i18next';

/** Sets `document.title` to "<page> · Älgamo CRM" (just the app name without a page). */
export function useDocumentTitle(page?: string): void {
  const { t } = useTranslation();
  useEffect(() => {
    document.title = page ? t('shell.documentTitle', { page }) : t('common.appName');
  }, [page, t]);
}
