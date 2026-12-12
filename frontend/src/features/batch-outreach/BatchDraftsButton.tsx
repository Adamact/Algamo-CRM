import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router';

import { type BatchSource, useOutlookReady } from '@/api/outreachBatches';
import { orgPath, useOrg } from '@/org/useOrg';
import { usePermission } from '@/org/usePermission';

interface BatchDraftsButtonProps {
  source: BatchSource;
  label: string;
  className?: string;
  role?: string;
  onDone?: () => void;
}

/**
 * "Skapa utkast för flera" / "Skapa utkast för vyn" (#145). Without a linked Outlook it
 * stays visible but unavailable, and says where to connect one.
 */
export function BatchDraftsButton({
  source,
  label,
  className = 'button',
  role,
  onDone,
}: BatchDraftsButtonProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const navigate = useNavigate();
  const canWrite = usePermission('records.write');
  const outlook = useOutlookReady();
  if (!canWrite) return null;
  const unavailable = !outlook.ready;
  return (
    <button
      type="button"
      role={role}
      className={className}
      aria-disabled={unavailable || undefined}
      title={unavailable && !outlook.loading ? t('batchOutreach.needsOutlook') : undefined}
      onClick={() => {
        if (unavailable) return;
        onDone?.();
        navigate(orgPath(organization.slug, '/utskick/ny'), { state: { source } });
      }}
    >
      {label}
    </button>
  );
}
