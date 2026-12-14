import { api } from '@/lib/api';
import { orgPath } from '@/org/useOrg';

/** The E-post card for the signed-in user in this organization (#69). Never tokens. */
export type MailCardState =
  | 'not_connected'
  | 'connected'
  | 'connected_elsewhere'
  | 'needs_reauth'
  | 'consent_required'
  | 'disconnected';

export interface MailAccountCard {
  state: MailCardState;
  linked_here: boolean;
  /** This organization's link, for "Sluta använda i {organisation}" (#70). */
  link_id: string | null;
  /** The owner must sign in again: the banner and the compose dialog (#70, #75). */
  needs_reauth: boolean;
  /** "Synka e-post i {organisation}" for this organization's link (#76). */
  sync_enabled: boolean;
  /** Five sync runs in a row failed; the worker keeps trying (#76). */
  sync_failing: boolean;
  /** "Vem i {organisation} ser dina e-postmeddelanden?" for this link (#80). */
  share_level?: ShareLevel | null;
  /** "Kalender" (#127): read-only meetings from this mailbox's calendar. */
  calendar?: CalendarCard | null;
  account: {
    id: string;
    provider: 'microsoft' | 'google';
    email_address: string;
    status: string;
    status_reason: string | null;
    last_synced_at: string | null;
  } | null;
}

export type CalendarShare = 'subject' | 'time_only';
export type CalendarSyncStatus = 'pending' | 'synced' | 'partial' | 'failing' | 'needs_consent';

export interface CalendarCard {
  /** Microsoft granted calendar read access. */
  consented: boolean;
  /** The calendar feeds this organization. */
  enabled: boolean;
  share: CalendarShare;
  status: CalendarSyncStatus | null;
  last_synced_at: string | null;
}

export function fetchMailAccount(slug: string): Promise<MailAccountCard> {
  return api(orgPath(slug, '/mail/account'));
}

/** "Använd i {organisation}": the already connected mailbox, no new consent. */
export function linkMailbox(slug: string): Promise<MailAccountCard> {
  return api(orgPath(slug, '/mail/links'), { method: 'POST' });
}

/** "Sluta använda i {organisation}": only this organization stops receiving mail. */
export function unlinkMailbox(slug: string, linkId: string): Promise<MailAccountCard> {
  return api(orgPath(slug, `/mail/links/${linkId}/unlink`), { method: 'POST' });
}

/** "Koppla från Outlook": every organization, and the tokens are deleted. */
export function disconnectMailbox(slug: string): Promise<MailAccountCard> {
  return api(orgPath(slug, '/mail/account/disconnect'), { method: 'POST' });
}

/** Full-page navigation to Microsoft (the API answers with a redirect). */
export function connectUrl(slug: string, replace = false): string {
  return `/api${orgPath(slug, '/mail/microsoft/connect')}${replace ? '?replace=1' : ''}`;
}

export const mailAccountKey = (slug: string) => ['org', slug, 'mail', 'account'] as const;

/** Where users remove the app's consent themselves (delegated scopes cannot revoke it). */
export const MICROSOFT_CONSENT_PAGES = {
  work: 'https://myapps.microsoft.com',
  personal: 'https://account.live.com/consent/Manage',
} as const;

/** "Synka nu" (#76): at most once a minute (429 `sync_rate_limited`). */
export function syncNow(slug: string): Promise<{ queued: boolean }> {
  return api(orgPath(slug, '/mail/account/sync'), { method: 'POST' });
}

/** "Synka e-post i {organisation}": the caller's own link in this organization. */
export function setLinkSync(
  slug: string,
  linkId: string,
  syncEnabled: boolean,
): Promise<MailAccountCard> {
  return api(orgPath(slug, `/mail/links/${linkId}`), {
    method: 'PATCH',
    json: { sync_enabled: syncEnabled },
  });
}

/** The organization's mail settings (#76): days of history a new mailbox brings in. */
export type MailOrgSettings = {
  backfill_days: number;
  /** Mail sent directly from Outlook, without a CRM draft, counts as outreach (#81). */
  count_direct_outlook_sends: boolean;
  /** Any later message from the contact is a reply, not only one in the thread (#82, #126). */
  count_any_message_as_reply?: boolean;
  /** "Standard för nya anslutningar" (#80). */
  default_email_share_level?: ShareLevel;
};

export const mailOrgSettingsKey = (slug: string) => ['org', slug, 'settings', 'mail'] as const;

export function fetchMailOrgSettings(slug: string): Promise<MailOrgSettings> {
  return api(orgPath(slug, '/settings/sections/mail'));
}

export function saveMailOrgSettings(
  slug: string,
  values: Partial<MailOrgSettings>,
): Promise<MailOrgSettings> {
  return api(orgPath(slug, '/settings/sections/mail'), { method: 'PATCH', json: values });
}

// --- synced email on records (#80) ---------------------------------------------------------

/** How much of a member's synced email the other members see, least first. */
export type ShareLevel = 'metadata' | 'subject' | 'full';
export const SHARE_LEVELS: readonly ShareLevel[] = ['metadata', 'subject', 'full'];

export function setShareLevel(slug: string, shareLevel: ShareLevel): Promise<MailAccountCard> {
  return api(orgPath(slug, '/mail/visibility'), {
    method: 'PUT',
    json: { share_level: shareLevel },
  });
}

export interface EmailParticipant {
  role: 'from' | 'to' | 'cc' | 'bcc';
  address: string;
  name: string | null;
  contact_id?: string | null;
  contact_name?: string | null;
  member_user_id?: string | null;
}

export interface EmailMessageItem {
  type: 'message';
  id: string;
  at?: string;
  event: 'sent' | 'received' | 'reply' | 'auto_reply' | 'bounce';
  direction: 'inbound' | 'outbound';
  subject: string | null;
  body_preview: string | null;
  body_text?: string | null;
  conversation_id: string | null;
  sent_at: string | null;
  received_at: string | null;
  has_attachments: boolean;
  from: EmailParticipant | null;
  to: EmailParticipant[];
  cc: EmailParticipant[];
  /** Only for the member in whose mailbox it was found. */
  web_link: string | null;
  shared_by_user_id: string | null;
  shared_by_name: string | null;
  /** null: nothing hidden; "body"; "subject_and_body". */
  redacted: 'body' | 'subject_and_body' | null;
  access: 'owner' | ShareLevel;
}

export interface EmailDraftItem {
  type: 'draft';
  id: string;
  at?: string;
  event: 'draft';
  status: 'not_sent_yet' | 'sent' | 'not_sent' | 'deleted';
  subject: string;
  to: string[];
  cc: string[];
  user_id: string;
  contact_id: string;
  deal_id: string | null;
  sent_at: string | null;
  /** Prepared despite "Kontakta inte", and why (#112). */
  dnc_override_reason?: string | null;
  /** How it was opened; `gmail` reads "Utkast öppnat i Gmail" (#124). */
  open_method?: string;
  /** Made by an utskick (#144): "(utskick: {namn})" links to its report. */
  batch?: { id: string; name: string } | null;
}

export type EmailItem = EmailMessageItem | EmailDraftItem;
export type EmailFilter = 'all' | 'sent' | 'received' | 'drafts';
export type EmailRecordType = 'person' | 'company' | 'deal';

export interface RecordEmailsPage {
  items: EmailItem[];
  next_cursor: string | null;
  users: Record<string, { name: string | null; inactive: boolean; unknown: boolean }>;
  mailbox_linked: boolean;
}

export const recordEmailsKey = (
  slug: string,
  entity: EmailRecordType,
  id: string,
  filter: EmailFilter,
) => ['org', slug, 'record-emails', entity, id, filter] as const;

export function fetchRecordEmails(
  slug: string,
  entity: EmailRecordType,
  id: string,
  filter: EmailFilter,
  cursor?: string | null,
): Promise<RecordEmailsPage> {
  const params = new URLSearchParams({ filter });
  if (cursor) params.set('cursor', cursor);
  return api(orgPath(slug, `/records/${entity}/${id}/emails?${params.toString()}`));
}

export function fetchEmailMessage(
  slug: string,
  messageId: string,
): Promise<{ message: EmailMessageItem }> {
  return api(orgPath(slug, `/emails/${messageId}`));
}
