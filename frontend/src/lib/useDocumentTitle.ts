import { useContext, useEffect } from 'react';
import { useTranslation } from 'react-i18next';

import { OrgReactContext } from '@/org/useOrg';

/**
 * Sets `document.title`: "<page> · <organization>" inside an organization (so the tab
 * says which one), "<page> · Älgamo CRM" elsewhere, just the app name without a page.
 */
export function useDocumentTitle(page?: string): void {
  const { t } = useTranslation();
  const org = useContext(OrgReactContext)?.organization.name;
  useEffect(() => {
    if (!page) document.title = t('common.appName');
    else if (org) document.title = t('shell.documentTitleInOrg', { page, org });
    else document.title = t('shell.documentTitle', { page });
  }, [page, org, t]);
}
