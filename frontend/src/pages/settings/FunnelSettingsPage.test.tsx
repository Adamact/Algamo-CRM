import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { FunnelSettings } from '@/api/dashboard';
import { expectNoA11yViolations } from '@/test/a11y';
import { renderApp, signedInMember } from '@/test/renderApp';

const URL = '/api/o/exempel/settings/dashboard/funnel';

function settings(overrides: Partial<FunnelSettings> = {}): FunnelSettings {
  return {
    id: 'o1',
    last_step_label: 'Kund',
    updated_at: '2026-12-01T10:00:00+00:00',
    updated_by: { id: 'u1', name: 'Anna Berg' },
    can_edit: true,
    pipelines: [
      {
        id: 'p1',
        name: 'Försäljning',
        kind: 'sales',
        stages: [
          { id: 's1', name: 'Kontaktad', category: 'open', funnel_step: null },
          { id: 's2', name: 'Möte bokat', category: 'open', funnel_step: 'meeting' },
          { id: 's3', name: 'Offert skickad', category: 'open', funnel_step: 'offer' },
          { id: 's4', name: 'Vunnen', category: 'won', funnel_step: 'won' },
        ],
      },
    ],
    ...overrides,
  };
}

function bodyOf(init: RequestInit | undefined): unknown {
  return JSON.parse(String(init?.body));
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('FunnelSettingsPage', () => {
  it('saves the changed stages and the last step name with the loaded version', async () => {
    const fetchMock = signedInMember('production', {
      [`GET ${URL}`]: () => Response.json(settings()),
      [`PUT ${URL}`]: () => Response.json(settings({ updated_at: '2026-12-02T10:00:00+00:00' })),
    });
    const { container } = renderApp('/o/exempel/settings/dashboard');

    const offer = await screen.findByLabelText('Offert skickad');
    expect(offer).toHaveValue('offer');
    const group = screen.getByRole('group', { name: 'Steg i tratten: Försäljning' });
    expect(within(group).getByLabelText('Vunnen')).toHaveValue('won');
    expect(screen.getByRole('button', { name: 'Spara' })).toBeDisabled();
    await expectNoA11yViolations(container);

    fireEvent.change(screen.getByLabelText('Namn på sista steget'), {
      target: { value: ' Avtal ' },
    });
    // The last step's option follows the name.
    expect(within(offer).getByRole('option', { name: 'Avtal' })).toBeInTheDocument();
    fireEvent.change(offer, { target: { value: '' } });
    fireEvent.change(screen.getByLabelText('Kontaktad'), { target: { value: 'meeting' } });
    fireEvent.click(screen.getByRole('button', { name: 'Spara' }));

    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'PUT')).toBe(true),
    );
    const put = fetchMock.mock.calls.find(([, init]) => init?.method === 'PUT');
    expect(bodyOf(put?.[1])).toEqual({
      last_step_label: 'Avtal',
      stages: [
        { stage_id: 's1', funnel_step: 'meeting' },
        { stage_id: 's3', funnel_step: null },
      ],
      expected_updated_at: '2026-12-01T10:00:00+00:00',
    });
  });

  it('refuses an empty name and shows the conflict message', async () => {
    signedInMember('production', {
      [`GET ${URL}`]: () => Response.json(settings()),
      [`PUT ${URL}`]: () => Response.json({ error: { code: 'stale_write' } }, { status: 409 }),
    });
    renderApp('/o/exempel/settings/dashboard');
    const name = await screen.findByLabelText('Namn på sista steget');
    fireEvent.change(name, { target: { value: '  ' } });
    expect(screen.getByRole('button', { name: 'Spara' })).toBeDisabled();
    fireEvent.change(name, { target: { value: 'Sponsor' } });
    fireEvent.click(screen.getByRole('button', { name: 'Spara' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Inställningarna har ändrats av någon annan. Ladda om sidan.',
    );
  });

  it('is read-only for members', async () => {
    signedInMember('production', {
      [`GET ${URL}`]: () => Response.json(settings({ can_edit: false })),
    });
    renderApp('/o/exempel/settings/dashboard');
    expect(await screen.findByLabelText('Offert skickad')).toBeDisabled();
    expect(screen.queryByRole('button', { name: 'Spara' })).not.toBeInTheDocument();
  });
});
