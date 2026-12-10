import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import { PageHeader } from '@/components/shell/PageHeader';
import { orgPath, useOrg } from '@/org/useOrg';

import './settings.css';

/**
 * Inställningar → Import (#61): the way to Importhistorik, where every import of the
 * organization is listed, can be resumed and, for 30 days, undone.
 */
export function ImportSettingsSection() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  return (
    <>
      <PageHeader title={t('settings.sections.import')} />
      <section className="settings-form">
        <p className="settings-form__hint">{t('settings.import.help')}</p>
        <p>
          <Link className="button" to={orgPath(organization.slug, '/importera/historik')}>
            {t('settings.import.history')}
          </Link>{' '}
          <Link className="button" to={orgPath(organization.slug, '/importera')}>
            {t('imports.history.importRecords')}
          </Link>
        </p>
      </section>
    </>
  );
}
