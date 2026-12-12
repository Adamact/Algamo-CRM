import { describe, expect, it } from 'vitest';

import { ApiError } from '@/lib/api';

import { inlineMessage } from './useSaveField';

function invalid(field: string, reason = 'invalid') {
  return new ApiError(422, 'invalid_field', null, { field, reason });
}

describe('inlineMessage', () => {
  it('says what a valid value looks like for the contact fields', () => {
    expect(inlineMessage(invalid('linkedin_url'))).toMatch(/^Ange en adress på linkedin\.com/);
    expect(inlineMessage(invalid('country'))).toMatch(/kod med två bokstäver/);
    expect(inlineMessage(invalid('website_url'))).toMatch(/^Ange en webbadress/);
    expect(inlineMessage(invalid('phone'))).toMatch(/^Ange ett telefonnummer/);
    expect(inlineMessage(invalid('mobile_phone'))).toMatch(/^Ange ett telefonnummer/);
    expect(inlineMessage(invalid('domain'))).toMatch(/^Ange en domän/);
    expect(inlineMessage(invalid('postal_code'))).toMatch(/postnummer med fem siffror/);
  });

  it('keeps the general message for other fields and "required" for empty ones', () => {
    expect(inlineMessage(invalid('city'))).toBe('Kontrollera värdet.');
    expect(inlineMessage(invalid('linkedin_url', 'required'))).toBe('Fältet måste fyllas i.');
  });
});
