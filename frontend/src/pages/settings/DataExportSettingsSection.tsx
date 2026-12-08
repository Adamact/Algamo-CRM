import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { exportBackup } from '@/api/export';
import { saveFile } from '@/api/gdpr';
import { PageHeader } from '@/components/shell/PageHeader';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { useOrg } from '@/org/useOrg';

import './settings.css';

/**
 * Inställningar → Data och export (#64): "Exportera all data", the organization's backup
 * as a zip with one CSV per table, history and the trash included. Owners and admins.
 */
export function DataExportSettingsSection() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const titleId = useId();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);

  async function run() {
    setBusy(true);
    setError(null);
    setDone(null);
    try {
      const { blob, filename } = await exportBackup(organization.slug);
      saveFile(blob, filename);
      setDone(filename);
    } catch (caught) {
      setError(
        caught instanceof ApiError && caught.status === 429
          ? t('export.backup.rateLimited')
          : caught instanceof ApiError
            ? errorMessage(caught)
            : t('errors.generic'),
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageHeader title={t('settings.sections.dataExport')} />
      <section className="settings-form" aria-labelledby={titleId}>
        <h2 id={titleId}>{t('export.backup.title')}</h2>
        <p>{t('export.backup.help')}</p>
        <button
          type="button"
          className="button button--primary"
          disabled={busy}
          onClick={() => void run()}
        >
          {busy ? t('export.backup.busy') : t('export.backup.submit')}
        </button>
        {done && <p role="status">{t('export.backup.done', { filename: done })}</p>}
        {error && <p role="alert">{error}</p>}
      </section>
    </>
  );
}
