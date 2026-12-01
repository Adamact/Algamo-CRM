import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

const SETTINGS = {
  default_legal_basis: 'legitimate_interest',
  lia_text: 'Vår avvägning.',
  lia_updated_at: null,
  lia_updated_by: null,
  privacy_notice_url: null,
  stale_after_months: 24,
};

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('GdprRequestsSection', () => {
  it('finds the subjects of an address and downloads the extract', async () => {
    const exportCall = vi.fn(
      () =>
        new Response(new Blob(['zip']), {
          status: 200,
          headers: {
            'Content-Disposition': 'attachment; filename="registerutdrag-2026-12-01.zip"',
          },
        }),
    );
    signedInMember('production', {
      'GET /api/o/exempel/settings/privacy': () => Response.json({ settings: SETTINGS }),
      'GET /api/o/exempel/gdpr/subjects': () =>
        Response.json({
          email: 'asa@angsbacka.test',
          contacts: [{ id: 'p1', name: 'Åsa Öberg', deleted_at: null }],
          users: [],
          unlinked_messages: 2,
        }),
      'POST /api/o/exempel/gdpr/export': exportCall,
    });
    vi.stubGlobal('URL', {
      ...URL,
      createObjectURL: vi.fn(() => 'blob:x'),
      revokeObjectURL: vi.fn(),
    });
    renderApp('/o/exempel/settings/privacy');

    const section = await screen.findByRole('region', { name: 'Begäran om registerutdrag' });
    fireEvent.change(within(section).getByLabelText('E-postadress'), {
      target: { value: 'asa@angsbacka.test' },
    });
    fireEvent.click(within(section).getByRole('button', { name: 'Sök' }));

    expect(await within(section).findByText(/Kontaktperson: Åsa Öberg/)).toBeInTheDocument();
    expect(within(section).getByText(/2 synkade e-postmeddelanden/)).toBeInTheDocument();
    expect(within(section).getByText(/Granska innehållet innan du lämnar ut det/)).toBeTruthy();
    fireEvent.click(
      within(section).getAllByRole('button', { name: 'Ladda ner registerutdrag' })[0]!,
    );

    await waitFor(() => expect(exportCall).toHaveBeenCalled());
    const [init] = exportCall.mock.calls[0] as unknown as [RequestInit];
    expect(JSON.parse(String(init.body))).toEqual({ contact_id: 'p1' });
  });

  it('is not shown to a member', async () => {
    signedInMember('production', {
      'GET /api/o/exempel/settings/privacy': () => Response.json({ settings: SETTINGS }),
      'GET /api/o/exempel/context': () =>
        Response.json({
          ...TEST_ORG,
          membership: { role: 'member', title: null },
          permissions: TEST_ORG.permissions.filter(
            (p) => p !== 'records.export' && p !== 'org.settings.update',
          ),
        }),
    });
    renderApp('/o/exempel/settings/privacy');

    expect(await screen.findByLabelText('Intresseavvägning')).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Begäran om registerutdrag' })).toBeNull();
  });
});
