import i18n from '@/i18n';
import { intlLocale } from '@/i18n/locale';

/**
 * `mailto:` links (RFC 6068) that open a prefilled message in the user's own mail client.
 * The CRM never sends email (R1); the user presses Send.
 *
 * Encoding: UTF-8 percent-encoding via encodeURIComponent (å = %C3%A5), CRLF line breaks
 * (%0D%0A). Never URLSearchParams: it encodes spaces as "+", which mail clients show.
 */

/** Mail clients and browsers cut longer mailto URLs; keep a margin under ~2,000. */
export const MAILTO_MAX_LENGTH = 1800;

export function encodeMailtoText(text: string): string {
  return encodeURIComponent(text.replace(/\r\n?/g, '\n')).replace(/%0A/g, '%0D%0A');
}

export function mailtoUrl(to: string, subject: string, body: string): string {
  // "@" may stay literal in the address part (RFC 6068, section 2).
  const address = encodeURIComponent(to).replace(/%40/g, '@');
  return `mailto:${address}?subject=${encodeMailtoText(subject)}&body=${encodeMailtoText(body)}`;
}

export interface InvitationMail {
  to: string;
  organization: string;
  link: string;
  expiresAt: string;
  timeZone: string;
  message?: string | null;
}

export function invitationSubject(mail: InvitationMail): string {
  return i18n.t('invitations.mail.subject', { org: mail.organization });
}

/** The full invitation text (also for "Kopiera meddelande"). */
export function invitationBody(mail: InvitationMail, includeMessage = true): string {
  const date = new Intl.DateTimeFormat(intlLocale(), {
    dateStyle: 'long',
    timeZone: mail.timeZone,
  }).format(new Date(mail.expiresAt));
  const parts = [
    i18n.t('invitations.mail.greeting'),
    i18n.t('invitations.mail.intro', { org: mail.organization }),
  ];
  if (includeMessage && mail.message?.trim()) parts.push(mail.message.trim());
  parts.push(`${i18n.t('invitations.mail.open')}\n${mail.link}`);
  parts.push(i18n.t('invitations.mail.expires', { date }));
  return parts.join('\n\n');
}

/**
 * The "Öppna i e-post" link. When the URL would be too long, the personal message is
 * left out (`messageDropped`); the UI then points to "Kopiera meddelande".
 */
export function invitationMailto(mail: InvitationMail): { href: string; messageDropped: boolean } {
  const subject = invitationSubject(mail);
  const full = mailtoUrl(mail.to, subject, invitationBody(mail));
  if (full.length <= MAILTO_MAX_LENGTH || !mail.message?.trim()) {
    return { href: full, messageDropped: false };
  }
  return { href: mailtoUrl(mail.to, subject, invitationBody(mail, false)), messageDropped: true };
}
