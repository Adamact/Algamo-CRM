import i18n from '@/i18n';
import { api } from '@/lib/api';
import { MAILTO_MAX_LENGTH, mailtoUrl } from '@/lib/mailto';
import { orgPath } from '@/org/useOrg';

/**
 * Admin consent for locked-down Microsoft 365 tenants (#71). The CRM never sends email
 * (R1): it prepares a link and a message that the member gives to their IT department.
 */

export type ConsentReason =
  'consent_required' | 'admin_approval_required' | 'request_sent' | 'not_assigned';

export type ConsentStatus = 'requested' | 'granted' | 'denied';

export interface TenantConsent {
  id: string;
  tenant_domain: string | null;
  tenant_known: boolean;
  status: ConsentStatus;
  granted_at: string | null;
}

export interface AdminConsentOverview {
  configured: boolean;
  /** Why Microsoft stopped the member's last attempt, when their mailbox still waits. */
  reason: ConsentReason | null;
  /** The tenant of the member's waiting mailbox is known: no domain field needed. */
  tenant_known: boolean;
  scopes: string[];
  privacy_policy_url: string | null;
  consents: TenantConsent[];
  /** "IT har godkänt Älgamo CRM – anslut Outlook nu" applies to this member. */
  banner: boolean;
}

/** What the link and the message for IT are built from. */
export interface ConsentLink {
  url: string;
  domain: string | null;
  scopes: string[];
  privacy_policy_url?: string | null;
}

export const adminConsentKey = (slug: string) => ['org', slug, 'mail', 'admin-consent'] as const;

export function fetchAdminConsent(slug: string): Promise<AdminConsentOverview> {
  return api(orgPath(slug, '/mail/admin-consent'));
}

/** Records the request in this organization and returns the link for IT. */
export function createConsentLink(slug: string, domain: string | null): Promise<ConsentLink> {
  return api(orgPath(slug, '/mail/admin-consent/link'), { method: 'POST', json: { domain } });
}

/** Signed out, for people whose tenant blocks even sign-in. Stores nothing. */
export function createPublicConsentLink(domain: string): Promise<ConsentLink> {
  return api('/public/mail/admin-consent-link', { method: 'POST', json: { domain } });
}

export function adminConsentPath(slug: string): string {
  return orgPath(slug, '/settings/email/admin-consent');
}

const SCOPE_LABELS = {
  openid: 'mail.adminConsent.scopes.openid',
  profile: 'mail.adminConsent.scopes.profile',
  email: 'mail.adminConsent.scopes.email',
  offline_access: 'mail.adminConsent.scopes.offline_access',
  'User.Read': 'mail.adminConsent.scopes.user_read',
  'Mail.ReadWrite': 'mail.adminConsent.scopes.mail_readwrite',
} as const;

/** What a permission is for, in Swedish; an unknown scope shows as its own name. */
export function scopeLabel(scope: string): string {
  return scope in SCOPE_LABELS ? i18n.t(SCOPE_LABELS[scope as keyof typeof SCOPE_LABELS]) : scope;
}

const ERROR_KEYS = {
  invalid_domain: 'mail.adminConsent.errors.invalid_domain',
  domain_required: 'mail.adminConsent.errors.domain_required',
  personal_account: 'mail.adminConsent.errors.personal_account',
  not_configured: 'mail.connect.errors.notConfigured',
  failed: 'mail.adminConsent.errors.failed',
} as const;

export function consentErrorMessage(code: string | undefined): string {
  const known = code !== undefined && code in ERROR_KEYS;
  return i18n.t(ERROR_KEYS[known ? (code as keyof typeof ERROR_KEYS) : 'failed']);
}

const IT_TEXT = {
  sv: {
    body: 'mail.adminConsent.itMessage.sv',
    organization: 'mail.adminConsent.itMessage.ourOrganizationSv',
    privacy: 'mail.adminConsent.itMessage.privacySv',
    link: 'mail.adminConsent.itMessage.linkSv',
  },
  en: {
    body: 'mail.adminConsent.itMessage.en',
    organization: 'mail.adminConsent.itMessage.ourOrganizationEn',
    privacy: 'mail.adminConsent.itMessage.privacyEn',
    link: 'mail.adminConsent.itMessage.linkEn',
  },
} as const;

/**
 * The message for IT, in Swedish and English: what the app is, the publisher, the exact
 * delegated permissions, EU hosting, the privacy notice (when configured) and that mail
 * is never sent.
 */
export function itMessage(link: ConsentLink): string {
  const scopes = link.scopes.join(', ');
  const part = (keys: (typeof IT_TEXT)[keyof typeof IT_TEXT]) => {
    const domain = link.domain ?? i18n.t(keys.organization);
    const text = [i18n.t(keys.body, { domain, scopes })];
    if (link.privacy_policy_url) text.push(i18n.t(keys.privacy, { url: link.privacy_policy_url }));
    text.push(i18n.t(keys.link, { link: link.url }));
    return text.join('\n\n');
  };
  return `${part(IT_TEXT.sv)}\n\n---\n\n${part(IT_TEXT.en)}`;
}

/**
 * "Öppna i e-post": only when the whole message fits in a mailto URL (the bilingual text
 * usually does not); otherwise null and the page offers "Kopiera meddelande till IT".
 */
export function itMailto(link: ConsentLink): string | null {
  const href = mailtoUrl('', i18n.t('mail.adminConsent.itMessage.subject'), itMessage(link));
  return href.length <= MAILTO_MAX_LENGTH ? href : null;
}
