import { describe, expect, it } from 'vitest';

import {
  encodeMailtoText,
  invitationBody,
  invitationMailto,
  MAILTO_MAX_LENGTH,
  mailtoUrl,
} from '@/lib/mailto';

const MAIL = {
  to: 'åsa.öberg@example.com',
  organization: 'Örebro Förening',
  link: 'https://crm.algamo.se/invite/abc123',
  expiresAt: '2026-12-15T10:00:00+00:00',
  timeZone: 'Europe/Stockholm',
};

describe('mailto', () => {
  it('percent-encodes UTF-8, never uses "+" for spaces, and uses CRLF', () => {
    expect(encodeMailtoText('å ä ö')).toBe('%C3%A5%20%C3%A4%20%C3%B6');
    expect(encodeMailtoText('rad 1\nrad 2')).toBe('rad%201%0D%0Arad%202');
    expect(encodeMailtoText('rad 1\r\nrad 2')).toBe('rad%201%0D%0Arad%202');
  });

  it('escapes & and ? so the message cannot end the body early', () => {
    const url = mailtoUrl('a@example.com', 'Hej & välkommen?', 'Fråga? Svar & mer');

    expect(url).toBe(
      'mailto:a@example.com?subject=Hej%20%26%20v%C3%A4lkommen%3F&body=Fr%C3%A5ga%3F%20Svar%20%26%20mer',
    );
    expect(url.split('&')).toHaveLength(2);
    expect(url.split('?')).toHaveLength(2);
  });

  it('builds the invitation in Swedish with the link and expiry date', () => {
    const body = invitationBody({ ...MAIL, message: 'Välkommen till styrelsen!' });

    expect(body).toBe(
      [
        'Hej!',
        'Du är inbjuden till Örebro Förening i Älgamo CRM.',
        'Välkommen till styrelsen!',
        'Öppna länken för att gå med:\nhttps://crm.algamo.se/invite/abc123',
        'Länken gäller till och med 15 december 2026.',
      ].join('\n\n'),
    );
    const { href, messageDropped } = invitationMailto({ ...MAIL, message: 'Hej & hå?' });
    expect(messageDropped).toBe(false);
    expect(href).toContain('mailto:%C3%A5sa.%C3%B6berg@example.com?subject=Inbjudan%20till');
    expect(href).toContain('Hej%20%26%20h%C3%A5%3F');
    expect(href).toContain('%0D%0A%0D%0A');
  });

  it('drops a long personal message to stay under the length limit', () => {
    const message = 'Långt meddelande med åäö. '.repeat(40);

    const { href, messageDropped } = invitationMailto({ ...MAIL, message });

    expect(messageDropped).toBe(true);
    expect(href.length).toBeLessThanOrEqual(MAILTO_MAX_LENGTH);
    expect(decodeURIComponent(href)).toContain('https://crm.algamo.se/invite/abc123');
    expect(decodeURIComponent(href)).not.toContain('Långt meddelande');
  });
});
