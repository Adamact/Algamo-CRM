import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { contactDraftsKey, fetchContactDrafts, markDraftSent } from '@/features/mail/compose/api';
import { Can } from '@/org/Can';
import { useOrg } from '@/org/useOrg';

import './compose/compose.css';

/** At most this many waiting drafts are listed on the contact page. */
const MAX_SHOWN = 3;

/**
 * **Utkast – ej skickat ännu** on the Kontaktperson page (#81): the drafts prepared for
 * the contact that nobody has sent (or that the CRM has not seen being sent), each with
 * **Markera som skickat**. Renders nothing when there are none.
 */
export function PendingDraftChip({ contactId }: { contactId: string }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  const key = contactDraftsKey(organization.slug, contactId);
  const drafts = useQuery({
    queryKey: key,
    queryFn: () => fetchContactDrafts(organization.slug, contactId),
  });
  const mark = useMutation({
    mutationFn: (draftId: string) => markDraftSent(organization.slug, draftId),
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: key }),
        queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'records'] }),
      ]);
    },
  });

  const waiting = (drafts.data ?? []).filter((draft) => draft.status === 'created');
  if (waiting.length === 0) return null;
  return (
    <ul className="pending-drafts" aria-label={t('mail.detectSent.pendingTitle')}>
      {waiting.slice(0, MAX_SHOWN).map((draft) => (
        <li key={draft.id} className="pending-drafts__item">
          <span className="pending-drafts__chip" title={draft.subject}>
            {t('mail.detectSent.pending')}
          </span>
          <Can permission="records.write">
            <button
              type="button"
              className="button button--link"
              disabled={mark.isPending}
              aria-label={t('mail.detectSent.markNamed', { subject: draft.subject })}
              onClick={() => mark.mutate(draft.id)}
            >
              {t('mail.detectSent.mark')}
            </button>
          </Can>
        </li>
      ))}
      {mark.isError && (
        <li>
          <span role="alert">{t('mail.detectSent.failed')}</span>
        </li>
      )}
    </ul>
  );
}
