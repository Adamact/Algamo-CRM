import { useQueryClient } from '@tanstack/react-query';

import { followUpsKey, useRefreshFollowUps } from '@/api/followUps';
import { useOrg } from '@/org/useOrg';

import { contactDraftsKey } from './api';

/** Every contact's waiting drafts, for a caller that does not know the contact. */
const allDraftsKey = (slug: string) => ['org', slug, 'mail', 'drafts'] as const;

/**
 * After a draft was created (#351), marked as sent, or seen in Skickat by the sync (#81).
 * A new draft shows as **Utkast – ej skickat ännu** with **Markera som skickat** and as
 * "Utkast skapat" on the timeline; a sent one makes the contact **Kontaktad** and starts
 * the follow-up timer. Everything that shows this is stale, not only the lists: the open
 * record page (status, Nästa uppföljning), its timeline and E-post tab, the contact's
 * waiting drafts, Följ upp idag ("Utkast öppnat") and the badge in the sidebar.
 *
 * Without `contactId` (a follow-up's or an offert's draft, whose contact the caller does
 * not hold) the waiting drafts of every contact are refreshed.
 */
export function useRefreshAfterDraft(contactId?: string) {
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  const refreshFollowUps = useRefreshFollowUps();
  const slug = organization.slug;
  return () =>
    Promise.all([
      queryClient.invalidateQueries({
        queryKey: contactId ? contactDraftsKey(slug, contactId) : allDraftsKey(slug),
      }),
      queryClient.invalidateQueries({ queryKey: ['org', slug, 'record-emails'] }),
      queryClient.invalidateQueries({ queryKey: followUpsKey(slug) }),
      refreshFollowUps(),
    ]);
}
