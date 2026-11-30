import { useTranslation } from 'react-i18next';

import { ComingSoon } from '@/components/states/ComingSoon';

/** Placeholder until its epic builds the page. */
export function CompaniesPage() {
  const { t } = useTranslation();
  return <ComingSoon title={t('nav.companies')} />;
}
