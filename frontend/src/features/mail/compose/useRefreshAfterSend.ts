import { useQueryClient } from '@tanstack/react-query';

import { followUpsKey, useRefreshFollowUps } from '@/api/followUps';
import { useOrg } from '@/org/useOrg';

import { contactDraftsKey } from './api';

/**
 * After a draft was marked as sent, or the sync saw it in Skickat (#81): the contact is
 * **Kontaktad** and the follow-up timer runs. Everything that shows this is stale, not
 * only the lists: the open record page (status, Nästa uppföljning), its timeline, the
 * contact's waiting drafts, Följ upp idag and the badge in the sidebar.
 */
export function useRefreshAfterSend(contactId: string) {
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  const refreshFollowUps = useRefreshFollowUps();
  const slug = organization.slug;
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: contactDraftsKey(slug, contactId) }),
      queryClient.invalidateQueries({ queryKey: followUpsKey(slug) }),
      refreshFollowUps(),
    ]);
}
