import { api } from '@/lib/api';
import { orgPath } from '@/org/useOrg';

/**
 * The compose dialog's API (#74, #75). The CRM prepares the email; the person sends it
 * from their own mail client (R1). There is no send call.
 */
/**
 * `imap_draft` (#126): a draft in the Drafts folder of the member's IMAP mailbox. The
 * server answers it for `outlook_web` when the member's mailbox here is an IMAP one.
 * `gmail` (#124): a prefilled Gmail compose window.
 */
export type OpenMethod = 'outlook_web' | 'gmail' | 'imap_draft' | 'eml' | 'mailto' | 'clipboard';
/**
 * What **Öppna utkast i** can be set to; copying is a one-off action. `outlook_web`
 * means "in my own mailbox", an IMAP one too.
 */
export type DefaultOpenMethod = Exclude<OpenMethod, 'clipboard' | 'imap_draft'>;

export const DEFAULT_OPEN_METHODS: DefaultOpenMethod[] = ['outlook_web', 'gmail', 'eml', 'mailto'];

export interface ComposeContext {
  contact: {
    id: string;
    name: string;
    preferred_language: 'sv' | 'en';
    do_not_contact: boolean;
    /** The primary address first. */
    emails: string[];
    company: { id: string; name: string } | null;
  };
  /** Other contacts at the same company, for **Kopia**. */
  colleagues: { id: string; name: string; email: string }[];
  /** Open deals of the contact or their company. */
  deals: { id: string; name: string }[];
  /** The caller's own mailbox in this organization. */
  mailbox: {
    state: 'linked' | 'needs_reauth' | 'none';
    email_address: string | null;
    /**
     * Linked and synced here: the CRM sees the send in Skickat by itself (#81), whatever
     * mail program the member presses Send in, so the dialog waits instead of asking.
     */
    detects_sent: boolean;
    /** `imap` (#126): the draft lands in the Drafts folder, with no link to open. */
    provider?: 'microsoft' | 'imap' | null;
    /**
     * The member's Gmail mailbox is synced here (#125): after **Öppna i Gmail** the dialog
     * waits for the send to show up in Skickat instead of asking.
     */
    gmail_detects_sent?: boolean;
  };
  /** Drafts other members prepared for this contact in the last seven days. */
  recent_drafts: { id: string; user_name: string; status: string; created_at: string }[];
  default_open_method: DefaultOpenMethod;
}

export interface DraftInput {
  draft_id: string;
  contact_id: string;
  to: string[];
  cc: string[];
  subject: string;
  body_text: string;
  template_id: string | null;
  deal_id: string | null;
  open_method: OpenMethod;
  /** "Skapa utkast ändå" for a contact marked "Kontakta inte" (#112): why. */
  override_reason?: string;
}

export interface DraftResult {
  draft_id: string;
  status: string;
  status_reason: string | null;
  open_method: OpenMethod;
  /** `server_draft_no_link` (#126): in the IMAP Drafts folder; nothing to open here. */
  kind?: 'server_draft_no_link';
  /** `outlook_web`: the draft in Outlook on the web. */
  url?: string | null;
  /** `gmail` (#124): the prefilled Gmail compose window; no Gmail draft exists. */
  gmail_url?: string;
  /** False: the text did not fit in the link and is copied to the clipboard instead. */
  gmail_body_in_url?: boolean;
  /** False: not even the subject fit in the link; the member types it in Gmail. */
  gmail_subject_in_url?: boolean;
  /** Recipients that did not fit in the link, for the member to add in Gmail. */
  gmail_missing_recipients?: string[];
  eml_url?: string;
  /** Null (with `mailto_reason: 'too_long'`) when the text does not fit in a link. */
  mailto_url?: string | null;
  mailto_reason?: 'too_long' | null;
  clipboard?: { subject_line: string; body: string; recipients: string; cc: string };
}

export const composeKey = (slug: string, contactId: string, dealId: string | null) =>
  ['org', slug, 'mail', 'compose', contactId, dealId] as const;

export function fetchComposeContext(
  slug: string,
  contactId: string,
  dealId: string | null,
): Promise<ComposeContext> {
  const query = dealId ? `?deal_id=${encodeURIComponent(dealId)}` : '';
  return api(`${orgPath(slug, `/mail/compose/${encodeURIComponent(contactId)}`)}${query}`);
}

export function createDraft(slug: string, input: DraftInput): Promise<DraftResult> {
  return api(orgPath(slug, '/mail/drafts'), { method: 'POST', json: { ...input } });
}

/** A prepared email as the lists show it (#74): never the text. */
export interface DraftSummary {
  id: string;
  user_id: string;
  contact_id: string;
  subject: string;
  open_method: OpenMethod;
  /** `created`: prepared and, as far as the CRM knows, not sent yet. */
  status: string;
  status_reason: string | null;
  sent_at: string | null;
  created_at: string;
  match_method: string | null;
  url: string | null;
}

export const contactDraftsKey = (slug: string, contactId: string) =>
  ['org', slug, 'mail', 'drafts', contactId] as const;

export function fetchContactDrafts(slug: string, contactId: string): Promise<DraftSummary[]> {
  return api<{ drafts: DraftSummary[] }>(
    `${orgPath(slug, '/mail/drafts')}?contact_id=${encodeURIComponent(contactId)}`,
  ).then((data) => data.drafts);
}

export const draftKey = (slug: string, draftId: string) =>
  ['org', slug, 'mail', 'draft', draftId] as const;

/** One draft's status, polled while the dialog waits for send detection (#81). */
export function fetchDraft(slug: string, draftId: string): Promise<DraftSummary> {
  return api<{ draft: DraftSummary }>(
    orgPath(slug, `/mail/drafts/${encodeURIComponent(draftId)}`),
  ).then((data) => data.draft);
}

/** **Markera som skickat** (#81): the member sent it themselves; works without a mailbox. */
export function markDraftSent(slug: string, draftId: string): Promise<{ draft: DraftSummary }> {
  return api(orgPath(slug, `/mail/drafts/${encodeURIComponent(draftId)}/mark-sent`), {
    method: 'POST',
    json: {},
  });
}

export interface MailPreferences {
  default_open_method: DefaultOpenMethod;
}

export const mailPreferencesKey = (slug: string) => ['org', slug, 'mail', 'preferences'] as const;

export function fetchMailPreferences(slug: string): Promise<MailPreferences> {
  return api(orgPath(slug, '/mail/preferences'));
}

export function saveMailPreferences(
  slug: string,
  preferences: MailPreferences,
): Promise<MailPreferences> {
  return api(orgPath(slug, '/mail/preferences'), { method: 'PUT', json: { ...preferences } });
}
