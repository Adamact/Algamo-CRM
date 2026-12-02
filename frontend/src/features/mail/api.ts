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
  account: {
    id: string;
    provider: 'microsoft' | 'google';
    email_address: string;
    status: string;
    status_reason: string | null;
    last_synced_at: string | null;
  } | null;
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
