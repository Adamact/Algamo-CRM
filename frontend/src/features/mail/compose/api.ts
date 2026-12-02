import { api } from '@/lib/api';
import { orgPath } from '@/org/useOrg';

/**
 * The compose dialog's API (#74, #75). The CRM prepares the email; the person sends it
 * from their own mail client (R1). There is no send call.
 */
export type OpenMethod = 'outlook_web' | 'eml' | 'mailto' | 'clipboard';
/** What **Öppna utkast i** can be set to; copying is a one-off action. */
export type DefaultOpenMethod = Exclude<OpenMethod, 'clipboard'>;

export const DEFAULT_OPEN_METHODS: DefaultOpenMethod[] = ['outlook_web', 'eml', 'mailto'];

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
  mailbox: { state: 'linked' | 'needs_reauth' | 'none'; email_address: string | null };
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
}

export interface DraftResult {
  draft_id: string;
  status: string;
  status_reason: string | null;
  open_method: OpenMethod;
  /** `outlook_web`: the draft in Outlook on the web. */
  url?: string | null;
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
  const params = new URLSearchParams({ contact_id: contactId });
  if (dealId) params.set('deal_id', dealId);
  return api(`${orgPath(slug, '/mail/compose')}?${params.toString()}`);
}

export function createDraft(slug: string, input: DraftInput): Promise<DraftResult> {
  return api(orgPath(slug, '/mail/drafts'), { method: 'POST', json: { ...input } });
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
