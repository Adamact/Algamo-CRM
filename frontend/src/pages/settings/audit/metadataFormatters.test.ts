import { describe, expect, it } from 'vitest';

import { auditActionLabel } from '@/lib/audit';

import { formatMetadata } from './metadataFormatters';

describe('Google sign-in and Öppna utkast i in the audit log (#124)', () => {
  it('labels the new actions', () => {
    expect(auditActionLabel('auth.identity_linked')).toBe('Inloggningskonto kopplat');
    expect(auditActionLabel('mail_preference.open_method_changed')).toBe('Öppna utkast i ändrat');
  });

  it('names the provider of a sign-in and of a linked account', () => {
    expect(formatMetadata('auth.signed_in', { method: 'google' })).toEqual([
      { label: 'Inloggning med', value: 'Google' },
    ]);
    expect(formatMetadata('auth.identity_linked', { provider: 'google', user_id: 'u1' })).toEqual([
      { label: 'Konto', value: 'Google' },
    ]);
    expect(
      formatMetadata('auth.sign_in_failed', { method: 'google', reason: 'no_invitation' }),
    ).toEqual([
      { label: 'Inloggning med', value: 'Google' },
      { label: 'reason', value: 'no_invitation' },
    ]);
  });

  it('shows the old and the new Öppna utkast i choice by name', () => {
    expect(
      formatMetadata('mail_preference.open_method_changed', {
        from_method: 'outlook_web',
        to_method: 'gmail',
      }),
    ).toEqual([
      { label: 'Tidigare val', value: 'Outlook på webben' },
      { label: 'Nytt val', value: 'Gmail' },
    ]);
  });
});
