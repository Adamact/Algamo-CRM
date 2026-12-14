import { useQueryClient } from '@tanstack/react-query';

import { notificationSummaryKey } from '@/api/notifications';
import type { Task } from '@/api/tasks';
import type { DraftResult } from '@/features/mail/compose/api';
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
    kind: FollowUpKind;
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
      // Record pages: Nästa uppföljning (#93) moves with every follow-up change.
      queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'record'] }),
      // The Uppföljning badge in the sidebar (#96).
      queryClient.invalidateQueries({ queryKey: notificationSummaryKey(organization.slug) }),
    ]);
}

/** `quote_expiry`: a sent offert's "Giltig till" is near (#121). */
export type FollowUpKind = 'no_reply' | 'final_review' | 'manual' | 'quote_expiry';

/** A follow-up as the action endpoints return it (#91). */
export interface FollowUp {
  id: string;
  contact_id: string | null;
  company_id: string | null;
  deal_id: string | null;
  owner_user_id: string;
  kind: FollowUpKind;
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
  /** quote_expiry (#121): the offert and the "Giltig till" the reminder is for. */
  quote_id?: string | null;
  quote_valid_until?: string | null;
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

/* "Följ upp idag" (#90): the queue, the side panel and the bulk actions. */

/** `ansvarig` on the page: `me`, `all` or a member's user id. */
export type QueueOwner = 'me' | 'all' | (string & {});
export type QueueKind = 'all' | 'automatic' | 'manual';

export interface QueueFilters {
  owner: QueueOwner;
  kind: QueueKind;
  q: string;
  /** "Visa uppgifter" (#95): include the Uppgifter section. */
  tasks: boolean;
}

export type QueueSectionKey = 'overdue' | 'today' | 'upcoming' | 'ownerless';

interface Named {
  id: string;
  name: string;
}

export interface QueueRow {
  follow_up: FollowUp;
  contact: Named | null;
  company: Named | null;
  deal: Named | null;
  owner: { user_id: string; name: string; initials: string; active: boolean };
  /** Working days between the due date and today; 0 when not overdue. */
  overdue_working_days: number;
  /** The latest outreach sent to the contact. */
  last_contact: {
    occurred_at: string;
    channel: OutreachChannel | null;
    working_days_ago: number;
    /**
     * An email's subject as this member may see it (#384): what was typed when it was
     * logged by hand, or the synced mail's subject if its sender's share level allows it.
     * Null otherwise, and always for calls and other channels.
     */
    subject: string | null;
  } | null;
  draft_opened: boolean;
  /** final_review: how many attempts were made; otherwise null. */
  attempts: number | null;
  /** Whether **Öppna utkast** can prepare a draft for this row (#92). */
  draft?: QueueDraftState;
  /** quote_expiry (#121): the offert that is about to expire. */
  quote?: QueueQuote | null;
}

export interface QueueQuote {
  id: string;
  quote_number: string;
  title: string;
  /** YYYY-MM-DD */
  valid_until: string;
  /** The quote's Kontaktperson was removed: no draft until another is chosen. */
  contact_deleted: boolean;
}

/** Why **Öppna utkast** is not available (#92); each has its own tooltip. */
export type DraftUnavailableReason =
  | 'no_email'
  | 'no_contact'
  | 'do_not_contact'
  /** A quote reminder whose offert has no Kontaktperson (#121). */
  | 'choose_recipient'
  /** A quote reminder whose Kontaktperson was removed (#121). */
  | 'contact_deleted';

export interface QueueDraftState {
  available: boolean;
  reason: DraftUnavailableReason | null;
}

export interface QueueSection {
  /** Other keys may come; the page shows the ones it knows. */
  key: string;
  count: number;
  has_more: boolean;
  rows: QueueRow[];
  /** Only in the `tasks` section (#95): its rows are tasks, as on Uppgifter. */
  tasks?: Task[];
}

export interface FollowUpQueue {
  /** Today in the organization's time zone (YYYY-MM-DD). */
  today: string;
  /** The earliest open due date matching the filters, for the empty state. */
  next_due_date: string | null;
  max_attempts: number;
  sections: QueueSection[];
}

export const followUpQueueKey = (slug: string, filters: QueueFilters) =>
  [...followUpsKey(slug), 'queue', filters] as const;

/** The queue; `section: 'overdue'` returns the whole Försenade section ("Visa fler"). */
export function fetchFollowUpQueue(
  slug: string,
  filters: QueueFilters,
  section?: 'overdue',
): Promise<FollowUpQueue> {
  const params = new URLSearchParams({ owner: filters.owner, kind: filters.kind });
  if (filters.q) params.set('q', filters.q);
  if (section) params.set('section', section);
  else if (filters.tasks) params.set('tasks', 'true');
  return api(`${orgPath(slug, '/follow-ups/queue')}?${params.toString()}`);
}

export interface QueueRecentOutreach {
  id: string;
  type: string;
  channel: OutreachChannel | null;
  occurred_at: string;
  /** `manual`: a member logged it by hand, so it reads "Loggat", never "Skickat". */
  source: 'graph' | 'imap' | 'gmail' | 'manual' | 'import';
  /** Only for entries a member logged by hand. */
  subject: string | null;
}

export interface QueueContactSummary {
  contact: {
    id: string;
    name: string;
    title: string | null;
    company: Named | null;
    email: string | null;
    phone: string | null;
    status: string | null;
  };
  outreach: QueueRecentOutreach[];
}

/** The side panel: a contact summary and the last 3 outreach events. */
export function fetchQueueContact(slug: string, contactId: string): Promise<QueueContactSummary> {
  return api(orgPath(slug, `/follow-ups/queue/contacts/${encodeURIComponent(contactId)}/recent`));
}

/** No skip and no drafts in bulk (R9). */
export type BulkFollowUpAction = 'snooze' | 'complete' | 'reassign';

export type BulkSkipReason = 'stale_write' | 'follow_up_state' | 'not_found' | 'invalid_action';

export interface BulkFollowUpResult {
  batch_id: string;
  applied: string[];
  skipped: { id: string; reason: BulkSkipReason | (string & {}) }[];
  undo_token: string | null;
  undo_seconds: number;
}

/** Many rows at once; each carries its concurrency token, stale rows are skipped. */
export function bulkFollowUps(
  slug: string,
  action: BulkFollowUpAction,
  followUps: Pick<FollowUp, 'id' | 'updated_at'>[],
  params: Record<string, unknown>,
): Promise<BulkFollowUpResult> {
  return api(orgPath(slug, '/follow-ups/bulk'), {
    method: 'POST',
    json: {
      action,
      items: followUps.map((row) => ({ id: row.id, expected_updated_at: row.updated_at })),
      params,
    },
  });
}

/* "Öppna utkast" (#92): the follow-up's draft, prepared by the server. Nothing is sent (R1). */

/**
 * The compose dialog's draft answer (#74, #75: `open_method`, the Outlook `url`, or the
 * mailto link, the .eml and the text to copy) plus what is specific to a follow-up.
 */
export interface FollowUpDraftResult extends DraftResult {
  /** A draft of this follow-up that was still a draft in the mailbox was reopened. */
  reused: boolean;
  /** Template variables without a value (Swedish names), for "Saknar värde: …". */
  missing: string[];
  /** The Outlook connection has expired: the draft fell back to the member's mail program. */
  reconnect: boolean;
}

/**
 * Prepare the draft of a follow-up and say how to open it. Without `openAnyway` a draft
 * with variables missing a value is refused with `409 missing_values`
 * (`details.missing`), so the member can decide.
 */
export function openFollowUpDraft(
  slug: string,
  followUpId: string,
  openAnyway = false,
): Promise<FollowUpDraftResult> {
  return api(orgPath(slug, `/follow-ups/${encodeURIComponent(followUpId)}/draft`), {
    method: 'POST',
    json: { open_anyway: openAnyway },
  });
}
