import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import { orgPath, useOrg } from '@/org/useOrg';

/** Always on the confirm step (#145): Microsoft 365's sending limits and the domain's reputation. */
export function SendingLimitsWarning() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  return (
    <aside className="batch-outreach__warning" aria-label={t('batchOutreach.limits.title')}>
      <p>
        <strong>{t('batchOutreach.limits.title')}</strong> {t('batchOutreach.limits.text')}
      </p>
      <Link to={orgPath(organization.slug, '/utskick/guide')}>
        {t('batchOutreach.limits.readMore')}
      </Link>
    </aside>
  );
}
