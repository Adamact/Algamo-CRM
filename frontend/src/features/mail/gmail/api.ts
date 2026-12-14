import { api } from '@/lib/api';
import { orgPath } from '@/org/useOrg';

/**
 * "Anslut Gmail" (#125): a Gmail or Google Workspace mailbox, read-only. The CRM reads
 * sender, recipients, subject and date (`gmail.metadata`) to see sends and replies; it can
 * never send or read the content (R1). Never a token in an answer.
 */
export type GmailCardState = 'not_connected' | 'connected' | 'connected_elsewhere' | 'needs_reauth';

export interface GmailCard {
  /** Offered at all: the owner has set Google up and turned Gmail sync on. */
  available: boolean;
  state: GmailCardState;
  linked_here: boolean;
  link_id: string | null;
  sync_enabled: boolean;
  /** "Gmail-anslutningen har gått ut – Återanslut". */
  needs_reauth: boolean;
  account: {
    id: string;
    provider: 'google';
    email_address: string;
    status: string;
    status_reason: string | null;
    /** The last sync that worked; null until the first one. */
    last_synced_at: string | null;
  } | null;
  sync: {
    status: 'pending' | 'ok' | 'resyncing' | 'failed' | 'auth_failed';
    failing: boolean;
    failure_count: number;
    /** When the next try is, while backing off. */
    retry_after: string | null;
    last_error: string | null;
    last_full_sync_at: string | null;
  } | null;
}

export const gmailCardKey = (slug: string) => ['org', slug, 'mail', 'gmail'] as const;

export function fetchGmailCard(slug: string): Promise<GmailCard> {
  return api(orgPath(slug, '/mail/google'));
}

/** Google's consent screen, for exactly `gmail.metadata` (a full-page navigation). */
export function gmailConnectUrl(slug: string): string {
  return `/api${orgPath(slug, '/mail/google/connect')}`;
}

export function linkGmail(slug: string): Promise<GmailCard> {
  return api(orgPath(slug, '/mail/google/link'), { method: 'POST' });
}

/** "Koppla från Gmail": every organization; the grant is revoked at Google. */
export function disconnectGmail(slug: string): Promise<GmailCard> {
  return api(orgPath(slug, '/mail/google/disconnect'), { method: 'POST' });
}

/** "Synka nu": at most once a minute (429 `sync_rate_limited`). */
export function syncGmailNow(slug: string): Promise<{ queued: boolean }> {
  return api(orgPath(slug, '/mail/google/sync'), { method: 'POST' });
}

/** Synced in this organization: the CRM sees a Gmail send by itself (#81). */
export function gmailDetectsSent(card: GmailCard | undefined): boolean {
  return Boolean(
    card?.available &&
    card.linked_here &&
    card.sync_enabled &&
    !card.needs_reauth &&
    card.account?.last_synced_at,
  );
}

/** `?gmail_error=` codes after Google's redirect (the rest: "Anslutningen misslyckades"). */
export const GMAIL_ERROR_KEYS = {
  gmail_forbidden_scope: 'mail.gmail.errors.forbiddenScope',
  gmail_scope_missing: 'mail.gmail.errors.scopeMissing',
  gmail_other_account: 'mail.gmail.errors.otherAccount',
  gmail_not_available: 'mail.gmail.errors.notAvailable',
  mailbox_connected_elsewhere: 'mail.connect.errors.connectedElsewhere',
  not_configured: 'mail.connect.errors.notConfigured',
  cancelled: 'mail.gmail.errors.cancelled',
} as const;

export type GmailErrorCode = keyof typeof GMAIL_ERROR_KEYS;

export function isGmailErrorCode(code: string): code is GmailErrorCode {
  return Object.hasOwn(GMAIL_ERROR_KEYS, code);
}
