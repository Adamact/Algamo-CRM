import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { useOrg } from '@/org/useOrg';

import { contactDraftsKey, markDraftSent } from './api';

interface SentPromptProps {
  draftId: string;
  contactId: string;
  /** "Inte än", or after the draft was marked. */
  onDone: () => void;
}

/**
 * **Har du skickat mejlet?** (#81): after an .eml, a mailto link or copied text, the CRM
 * cannot see the send by itself unless the mailbox is synced, so the member says so. Only
 * then is the contact **Kontaktad** and the follow-up timer started.
 */
export function SentPrompt({ draftId, contactId, onDone }: SentPromptProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  const mark = useMutation({
    mutationFn: () => markDraftSent(organization.slug, draftId),
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: contactDraftsKey(organization.slug, contactId) }),
        queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'records'] }),
        queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'people'] }),
      ]);
    },
  });

  if (mark.isSuccess) {
    return (
      <div className="compose__confirm" role="status">
        <p>{t('mail.detectSent.marked')}</p>
        <button type="button" className="button" onClick={onDone}>
          {t('mail.compose.done')}
        </button>
      </div>
    );
  }
  return (
    <div className="compose__confirm" role="group" aria-label={t('mail.detectSent.question')}>
      <p>{t('mail.detectSent.question')}</p>
      <button
        type="button"
        className="button button--primary"
        disabled={mark.isPending}
        onClick={() => mark.mutate()}
      >
        {t('mail.detectSent.yes')}
      </button>
      <button type="button" className="button" disabled={mark.isPending} onClick={onDone}>
        {t('mail.detectSent.notYet')}
      </button>
      {mark.isError && <p role="alert">{t('mail.detectSent.failed')}</p>}
    </div>
  );
}
