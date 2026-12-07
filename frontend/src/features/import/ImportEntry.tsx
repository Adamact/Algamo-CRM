import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import type { ImportShape } from '@/api/imports';
import { Can } from '@/org/Can';
import { orgPath, useOrg } from '@/org/useOrg';

/** "Importera" in a list toolbar (#56): opens the wizard with the list's shape chosen. */
export function ImportButton({ shape }: { shape: ImportShape }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  return (
    <Can permission="import">
      <Link className="button" to={orgPath(organization.slug, `/importera?shape=${shape}`)}>
        {t('imports.entry.button')}
      </Link>
    </Can>
  );
}

/**
 * Under an empty list: "Har du kunder i Excel? Importera dem" (Företag only) and the
 * guide "Så samlar du ihop dina kunduppgifter".
 */
export function ImportEmptyAction({
  shape,
  offerImport,
}: {
  shape: ImportShape;
  offerImport: boolean;
}) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  return (
    <Can permission="import">
      {offerImport && (
        <Link to={orgPath(organization.slug, `/importera?shape=${shape}`)}>
          {t('imports.entry.emptyCompanies')}
        </Link>
      )}
      <Link to={orgPath(organization.slug, '/importera/guide')}>
        {t('imports.entry.guideLink')}
      </Link>
    </Can>
  );
}
