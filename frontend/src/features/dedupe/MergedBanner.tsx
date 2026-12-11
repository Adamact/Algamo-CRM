import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import { orgPath, useOrg } from '@/org/useOrg';

import './dedupe.css';

const PATHS = { company: '/companies', person: '/people' } as const;

/** On a record merged into another (#62): where its data lives now (#63). */
export function MergedBanner({
  entity,
  survivorId,
}: {
  entity: 'company' | 'person';
  survivorId: string;
}) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  return (
    <div className="merged-banner" role="status">
      <p>{t('dedupe.mergedBanner.text')}</p>
      <Link className="button" to={orgPath(organization.slug, `${PATHS[entity]}/${survivorId}`)}>
        {t('dedupe.mergedBanner.open')}
      </Link>
    </div>
  );
}
