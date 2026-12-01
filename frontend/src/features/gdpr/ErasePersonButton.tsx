import { useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router';

import { ErasureDialog } from '@/components/privacy/ErasureDialog';
import { orgPath, useOrg } from '@/org/useOrg';
import { usePermission } from '@/org/usePermission';

const listeners = new Set<() => void>();

/** ⌘K "Radera permanent (GDPR)" (#116): the open contact page's button opens the dialog. */
export function requestPersonErasure(): void {
  for (const listener of [...listeners]) listener();
}

/**
 * "Radera permanent (GDPR)" in a contact's page header (#116): org admins only. After the
 * erasure the page no longer exists, so closing the dialog goes back to Kontaktpersoner.
 */
export function ErasePersonButton({ personId, name }: { personId: string; name: string | null }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const allowed = usePermission('gdpr.erase');
  const [open, setOpen] = useState(false);
  const [erased, setErased] = useState(false);

  useEffect(() => {
    if (!allowed) return undefined;
    const listener = () => setOpen(true);
    listeners.add(listener);
    return () => {
      listeners.delete(listener);
    };
  }, [allowed]);

  const close = useCallback(() => {
    setOpen(false);
    if (erased) {
      // Lists, searches and favorites may still show the person: start from fresh data.
      void queryClient.invalidateQueries({ queryKey: ['org', organization.slug] });
      void navigate(orgPath(organization.slug, '/people'), { replace: true });
    }
  }, [erased, navigate, organization.slug, queryClient]);

  if (!allowed) return null;
  return (
    <>
      <button type="button" className="button" onClick={() => setOpen(true)}>
        {t('gdpr.erasure.action')}
      </button>
      {open && (
        <ErasureDialog
          contactId={personId}
          contactName={name}
          onClose={close}
          onErased={() => setErased(true)}
        />
      )}
    </>
  );
}
