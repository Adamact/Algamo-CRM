import { screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { errorMessage } from '@/lib/errors';
import { renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('offboarding (#118)', () => {
  it('shows the read-only banner while the organization is offboarding', async () => {
    signedInMember('production', {
      'GET /api/o/exempel/context': () =>
        Response.json({
          ...TEST_ORG,
          organization: {
            ...TEST_ORG.organization,
            offboarding_scheduled_at: '2027-01-08T10:00:00Z',
          },
        }),
    });
    renderApp('/o/exempel/companies');

    expect(
      await screen.findByText('Organisationen avslutas 8 januari 2027 och är skrivskyddad.'),
    ).toBeInTheDocument();
  });

  it('turns the 409 into the same sentence', () => {
    expect(
      errorMessage({ code: 'org_offboarding', details: { scheduled_at: '2027-01-08T10:00:00Z' } }),
    ).toBe('Organisationen avslutas 8 januari 2027 och är skrivskyddad.');
  });
});
