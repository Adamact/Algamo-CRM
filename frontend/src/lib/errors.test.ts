import { describe, expect, it } from 'vitest';

import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';

describe('errorMessage', () => {
  it('returns the Swedish conflict text', () => {
    expect(errorMessage({ code: 'conflict' })).toBe(
      'Någon annan har ändrat posten. Ladda om och försök igen.',
    );
  });

  it.each([
    ['internal_error', 'Ett internt fel inträffade. Försök igen om en stund.'],
    ['unauthorized', 'Du behöver logga in igen.'],
    ['forbidden', 'Du saknar behörighet för detta.'],
    ['not_found', 'Det du letar efter finns inte längre.'],
    ['validation_error', 'Kontrollera de markerade fälten.'],
    ['rate_limited', 'För många försök. Vänta en stund och försök igen.'],
  ])('maps %s', (code, expected) => {
    expect(errorMessage({ code })).toBe(expected);
  });

  it('falls back to the generic message for unknown codes', () => {
    expect(errorMessage({ code: 'something_new' })).toBe('Något gick fel');
    expect(errorMessage({ code: 'toString' })).toBe('Något gick fel');
  });

  it('maps quote codes and field errors (#119)', () => {
    expect(errorMessage({ code: 'tier_in_use' })).toBe('Nivån används – inaktivera den i stället');
    expect(
      errorMessage({
        code: 'invalid_field',
        details: { field: 'amount_minor', reason: 'negative' },
      }),
    ).toBe('Beloppet kan inte vara negativt');
    expect(
      errorMessage({ code: 'invalid_field', details: { field: 'title', reason: 'toString' } }),
    ).toBe('Något gick fel');
  });

  it('accepts an ApiError', () => {
    expect(errorMessage(new ApiError(403, 'forbidden', 'req-1'))).toBe(
      'Du saknar behörighet för detta.',
    );
  });
});
