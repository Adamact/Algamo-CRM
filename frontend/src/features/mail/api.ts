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
  account: {
    id: string;
    provider: 'microsoft' | 'google';
    email_address: string;
    status: string;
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

/** Full-page navigation to Microsoft (the API answers with a redirect). */
export function connectUrl(slug: string, replace = false): string {
  return `/api${orgPath(slug, '/mail/microsoft/connect')}${replace ? '?replace=1' : ''}`;
}

export const mailAccountKey = (slug: string) => ['org', slug, 'mail', 'account'] as const;
