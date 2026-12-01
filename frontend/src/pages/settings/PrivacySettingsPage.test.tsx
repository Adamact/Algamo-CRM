import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { renderApp, signedInMember } from '@/test/renderApp';

const SETTINGS = {
  default_legal_basis: 'legitimate_interest',
  lia_text: null,
  lia_updated_at: null,
  lia_updated_by: null,
  privacy_notice_url: null,
  stale_after_months: 24,
};

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('PrivacySettingsPage', () => {
  it('prefills the template balancing test and saves the settings', async () => {
    const put = vi.fn(() => Response.json({ settings: SETTINGS }));
    signedInMember('production', {
      'GET /api/o/exempel/settings/privacy': () => Response.json({ settings: SETTINGS }),
      'PUT /api/o/exempel/settings/privacy': put,
    });
    renderApp('/o/exempel/settings/privacy');

    const lia = await screen.findByLabelText('Intresseavvägning');
    expect((lia as HTMLTextAreaElement).value).toMatch(/^Mall – gå igenom/);
    expect(
      screen.getByText('Mallen är ett exempel. Gå igenom den och spara er egen avvägning.'),
    ).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Länk till integritetsmeddelande'), {
      target: { value: 'https://exempel.test/integritet' },
    });
    fireEvent.change(screen.getByLabelText('Gallra efter (månader)'), { target: { value: '36' } });
    fireEvent.click(screen.getByRole('button', { name: 'Spara' }));

    await waitFor(() => expect(put).toHaveBeenCalled());
    const [init] = put.mock.calls[0] as unknown as [RequestInit];
    expect(JSON.parse(String(init.body))).toMatchObject({
      default_legal_basis: 'legitimate_interest',
      privacy_notice_url: 'https://exempel.test/integritet',
      stale_after_months: 36,
    });
  });
});
