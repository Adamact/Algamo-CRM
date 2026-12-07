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

/** A follow-up as the action endpoints return it (#91). */
export interface FollowUp {
  id: string;
  contact_id: string | null;
  company_id: string | null;
  deal_id: string | null;
  owner_user_id: string;
  kind: 'no_reply' | 'final_review' | 'manual';
  attempt_number: number | null;
  /** YYYY-MM-DD */
  due_date: string;
  original_due_date: string;
  status: 'open' | 'done' | 'replied' | 'skipped' | 'cancelled';
  resolution: string | null;
  resolution_note: string | null;
  manually_rescheduled: boolean;
  snooze_count: number;
  last_signal: 'auto_reply' | 'bounce' | null;
  note: string | null;
  completed_at: string | null;
  created_at: string;
  /** The concurrency token: sent back as `expected_updated_at` with the next action. */
  updated_at: string;
}

export interface FollowUpActionResult {
  follow_up: FollowUp;
  /** The next attempt or the reminder the action created. */
  created: FollowUp | null;
  /** For "Ångra"; null when undo is not available. */
  undo_token: string | null;
  undo_seconds: number;
}

export type FollowUpAction =
  | 'snooze'
  | 'skip'
  | 'complete'
  | 'mark-replied'
  | 'reassign'
  | 'close-sequence'
  | 'continue-sequence'
  | 'cancel';

export type SnoozePreset = 'tomorrow' | 'two_working_days' | 'next_week';

export const followUpsKey = (slug: string) => ['org', slug, 'follow-ups'] as const;

/** The open follow-ups of a contact or a deal. */
export function fetchFollowUps(
  slug: string,
  filter: { contactId?: string; dealId?: string },
): Promise<FollowUp[]> {
  const params = new URLSearchParams();
  if (filter.contactId) params.set('contact_id', filter.contactId);
  if (filter.dealId) params.set('deal_id', filter.dealId);
  return api<{ follow_ups: FollowUp[] }>(
    `${orgPath(slug, '/follow-ups')}?${params.toString()}`,
  ).then((data) => data.follow_ups);
}

/** One action on a follow-up; `expected_updated_at` makes a concurrent change a 409. */
export function followUpAction(
  slug: string,
  followUp: Pick<FollowUp, 'id' | 'updated_at'>,
  action: FollowUpAction,
  body: Record<string, unknown> = {},
): Promise<FollowUpActionResult> {
  return api(orgPath(slug, `/follow-ups/${encodeURIComponent(followUp.id)}/${action}`), {
    method: 'POST',
    json: { ...body, expected_updated_at: followUp.updated_at },
  });
}

/** "Ångra": the server applies the compensating change it kept under the token. */
export function undoFollowUpAction(slug: string, token: string): Promise<unknown> {
  return api(orgPath(slug, `/follow-ups/undo/${encodeURIComponent(token)}`), { method: 'POST' });
}

/** A manual reminder on a contact and/or a deal. */
export function createReminder(
  slug: string,
  body: {
    contact_id?: string;
    deal_id?: string;
    due_date: string;
    owner_user_id?: string;
    note?: string;
  },
): Promise<FollowUpActionResult> {
  return api(orgPath(slug, '/follow-ups'), { method: 'POST', json: { ...body } });
}
