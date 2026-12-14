import { api } from '@/lib/api';
import { orgPath } from '@/org/useOrg';

/**
 * "Anslut via IMAP" (#126): a mailbox at any email host (one.com, Loopia, Binero, ...).
 * Drafts go to its Drafts folder; a poll every ten minutes reads headers to see sends and
 * replies. There is no SMTP and no send (R1). The password is never part of an answer.
 */
export type ImapCardState =
  'not_connected' | 'connected' | 'connected_elsewhere' | 'needs_reauth' | 'disconnected';

export interface ImapCard {
  state: ImapCardState;
  linked_here: boolean;
  link_id: string | null;
  /** The server refused the stored password: "IMAP-inloggningen misslyckades". */
  needs_reauth: boolean;
  sync_enabled: boolean;
  account: {
    id: string;
    provider: 'imap';
    email_address: string;
    host: string;
    port: number;
    username: string;
    drafts_folder: string | null;
    sent_folder: string | null;
    status: string;
    status_reason: string | null;
    auth_failed_at: string | null;
    /** The last poll that reached every folder; null until the first one. */
    last_synced_at: string | null;
  } | null;
  sync: {
    status: 'pending' | 'ok' | 'failing';
    last_error: string | null;
    retry_after: string | null;
  } | null;
}

export interface ImapConnectInput {
  email_address: string;
  host: string;
  port: number;
  username: string;
  password: string;
  /** Chosen by the member when the server has no recognisable Drafts folder. */
  drafts_folder?: string | null;
}

export const imapCardKey = (slug: string) => ['org', slug, 'mail', 'imap'] as const;

export function fetchImapCard(slug: string): Promise<ImapCard> {
  return api(orgPath(slug, '/mail/imap'));
}

/** Tests the connection (TLS, sign-in, folders) before anything is saved. */
export function connectImap(slug: string, input: ImapConnectInput): Promise<ImapCard> {
  return api(orgPath(slug, '/mail/imap'), { method: 'POST', json: { ...input } });
}

export function linkImap(slug: string): Promise<ImapCard> {
  return api(orgPath(slug, '/mail/imap/link'), { method: 'POST' });
}

/** "Uppdatera lösenord": tested with a sign-in before it is stored. */
export function updateImapPassword(slug: string, password: string): Promise<ImapCard> {
  return api(orgPath(slug, '/mail/imap/password'), { method: 'PUT', json: { password } });
}

/** "Koppla från IMAP": every organization, and the password is deleted. */
export function disconnectImap(slug: string): Promise<ImapCard> {
  return api(orgPath(slug, '/mail/imap/disconnect'), { method: 'POST' });
}

/** "Synka nu": at most once a minute (429 `sync_rate_limited`). */
export function syncImapNow(slug: string): Promise<{ queued: boolean }> {
  return api(orgPath(slug, '/mail/imap/sync'), { method: 'POST' });
}

/** The connect errors with a message of their own (the rest: "Anslutningen misslyckades"). */
export const IMAP_ERROR_KEYS = {
  imap_auth_failed: 'mail.imap.errors.authFailed',
  imap_unreachable: 'mail.imap.errors.unreachable',
  imap_tls_failed: 'mail.imap.errors.tlsFailed',
  imap_host_not_found: 'mail.imap.errors.hostNotFound',
  imap_host_not_allowed: 'mail.imap.errors.hostNotAllowed',
  imap_protocol: 'mail.imap.errors.protocol',
  mailbox_busy: 'mail.imap.errors.busy',
  mailbox_connected_elsewhere: 'mail.connect.errors.connectedElsewhere',
  not_configured: 'mail.connect.errors.notConfigured',
  rate_limited: 'mail.imap.errors.rateLimited',
  invalid_field: 'mail.imap.errors.invalidField',
} as const;

export type ImapErrorCode = keyof typeof IMAP_ERROR_KEYS;

export function isImapErrorCode(code: string): code is ImapErrorCode {
  return Object.hasOwn(IMAP_ERROR_KEYS, code);
}
