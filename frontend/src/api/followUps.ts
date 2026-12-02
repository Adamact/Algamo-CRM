import { useQueryClient } from '@tanstack/react-query';

import { api } from '@/lib/api';
import { orgPath, useOrg } from '@/org/useOrg';

export type OutreachChannel = 'email' | 'phone' | 'linkedin' | 'other';
export const OUTREACH_CHANNELS: OutreachChannel[] = ['email', 'phone', 'linkedin', 'other'];

export interface LoggedOutreach {
  event_id: string;
  occurred_at: string;
  /** The follow-up this outreach started, if the organization's rules start one. */
  follow_up: {
    id: string;
    kind: 'no_reply' | 'final_review' | 'manual';
    attempt_number: number | null;
    due_date: string;
  } | null;
}

export interface OutreachLogInput {
  /** YYYY-MM-DD in the organization's time zone; today when left out. */
  date?: string;
  channel: OutreachChannel;
  subject?: string;
}

/** "Logga utskick" on a contact (#88): what the member did themselves; nothing is sent. */
export function logOutreach(
  slug: string,
  personId: string,
  body: OutreachLogInput,
): Promise<LoggedOutreach> {
  return api(orgPath(slug, `/people/${encodeURIComponent(personId)}/outreach-log`), {
    method: 'POST',
    json: { ...body },
  });
}

/** "Logga utskick" on a deal: the contact is chosen in the dialog. */
export function logDealOutreach(
  slug: string,
  dealId: string,
  body: OutreachLogInput & { contact_id: string },
): Promise<LoggedOutreach> {
  return api(orgPath(slug, `/deals/${encodeURIComponent(dealId)}/outreach-log`), {
    method: 'POST',
    json: { ...body },
  });
}

/** "Logga svar": the contact answered, on any channel. */
export function logReply(
  slug: string,
  personId: string,
  body: { date?: string; channel: OutreachChannel; deal_id?: string },
): Promise<LoggedOutreach> {
  return api(orgPath(slug, `/people/${encodeURIComponent(personId)}/reply-log`), {
    method: 'POST',
    json: { ...body },
  });
}

/** "Makulera": undo an outreach or a reply a member entered by hand. */
export function voidOutreachEvent(slug: string, eventId: string, reason: string): Promise<unknown> {
  return api(orgPath(slug, `/outreach-events/${encodeURIComponent(eventId)}/void`), {
    method: 'POST',
    json: { reason },
  });
}

export function fetchRecomputePreview(slug: string): Promise<{ count: number }> {
  return api(orgPath(slug, '/follow-ups/recompute/preview'));
}

export function startRecompute(
  slug: string,
): Promise<{ batch_id: string; flagged: number; queued: boolean }> {
  return api(orgPath(slug, '/follow-ups/recompute'), { method: 'POST' });
}

export function fetchRecomputeStatus(
  slug: string,
  batchId: string,
): Promise<{ done: boolean; changed: number }> {
  return api(orgPath(slug, `/follow-ups/recompute/status?batch_id=${encodeURIComponent(batchId)}`));
}

/** After logging or voiding: every timeline (the contact's, the deal's, the company's). */
export function useRefreshFollowUps() {
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  // The timelines, and what the contact page shows about the contact's outreach (#82):
  // the status, Senast svar and the bounce chip.
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'timeline'] }),
      queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'people'] }),
      queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'records'] }),
    ]);
}
