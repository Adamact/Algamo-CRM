import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { exportPersonalData, saveFile } from '@/api/gdpr';
import { useToast } from '@/components/toast/Toast';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { useOrg } from '@/org/useOrg';
import { usePermission } from '@/org/usePermission';

const listeners = new Set<() => void>();

/** ⌘K "Exportera personuppgifter" (#115): the open contact page's button runs it. */
export function requestPersonalDataExport(): void {
  for (const listener of [...listeners]) listener();
}

/**
 * "Exportera personuppgifter" in a contact's page header (#115): org admins only. Asks
 * the admin to review the extract before handing it over; the CRM never sends it (R1).
 */
export function ExportPersonalDataButton({ personId }: { personId: string }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const allowed = usePermission('records.export');
  const [busy, setBusy] = useState(false);

  async function run() {
    setBusy(true);
    try {
      const { blob, filename } = await exportPersonalData(organization.slug, {
        contact_id: personId,
      });
      saveFile(blob, filename);
      toast({ message: t('gdpr.warning'), duration: 10_000 });
    } catch (caught) {
      toast({ message: caught instanceof ApiError ? errorMessage(caught) : t('errors.generic') });
    } finally {
      setBusy(false);
    }
  }

  const latest = useRef(run);
  useEffect(() => {
    latest.current = run;
  });
  useEffect(() => {
    if (!allowed) return undefined;
    const listener = () => void latest.current();
    listeners.add(listener);
    return () => {
      listeners.delete(listener);
    };
  }, [allowed]);

  if (!allowed) return null;
  return (
    <button type="button" className="button" disabled={busy} onClick={() => void run()}>
      {t('gdpr.exportPerson')}
    </button>
  );
}
