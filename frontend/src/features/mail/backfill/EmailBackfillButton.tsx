import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { api, ApiError } from '@/lib/api';
import { orgPath, useOrg } from '@/org/useOrg';

interface BackfillStatus {
  status: 'idle' | 'running' | 'done' | 'queued';
  found: number;
}

const statusKey = (slug: string, personId: string) =>
  ['org', slug, 'people', personId, 'email-backfill'] as const;

/**
 * **Hämta e-posthistorik** (#79): looks for older mail with the contact's addresses in
 * the members' mailboxes (in the worker, with each member's own token), then shows
 * "Hämtar e-posthistorik…" and "{n} meddelanden hittades".
 */
export function EmailBackfillButton({ personId }: { personId: string }) {
  const { support } = useOrg();
  // A support session (#33) never searches the members' mailboxes; the API refuses it.
  if (support) return null;
  return <BackfillButton personId={personId} />;
}

function BackfillButton({ personId }: { personId: string }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  const key = statusKey(organization.slug, personId);
  const path = orgPath(organization.slug, `/people/${personId}/email-backfill`);
  const status = useQuery({
    queryKey: key,
    queryFn: () => api<BackfillStatus>(path),
    refetchInterval: (query) =>
      ['running', 'queued'].includes(query.state.data?.status ?? '') ? 2000 : false,
  });
  const start = useMutation({
    mutationFn: () => api<BackfillStatus>(path, { method: 'POST' }),
    onSuccess: () => {
      queryClient.setQueryData<BackfillStatus>(key, { status: 'queued', found: 0 });
    },
  });

  const state = status.data?.status ?? 'idle';
  const busy = start.isPending || state === 'running' || state === 'queued';
  return (
    <span className="email-backfill">
      <button type="button" className="button" disabled={busy} onClick={() => start.mutate()}>
        {t('mail.backfill.button')}
      </button>
      {busy && <span role="status">{t('mail.backfill.running')}</span>}
      {!busy && state === 'done' && (
        <span role="status">{t('mail.backfill.found', { count: status.data?.found ?? 0 })}</span>
      )}
      {start.isError && (
        <span role="alert">
          {start.error instanceof ApiError && start.error.code === 'queue_unavailable'
            ? t('mail.backfill.unavailable')
            : t('mail.backfill.failed')}
        </span>
      )}
    </span>
  );
}
