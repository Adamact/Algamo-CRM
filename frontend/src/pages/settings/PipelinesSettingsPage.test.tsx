import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { expectNoA11yViolations } from '@/test/a11y';
import { renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

const BASE = '/api/o/exempel/pipelines';

function stage(id: string, name: string, category: string, position: number) {
  return {
    id,
    key: id,
    name,
    category,
    probability: category === 'won' ? 100 : category === 'lost' ? 0 : 20,
    color: null,
    position,
    updated_at: `2026-12-01T10:00:0${position}Z`,
  };
}

const PIPELINE = {
  id: 'p1',
  name: 'Försäljning',
  kind: 'sales',
  is_default: true,
  currency: 'SEK',
  position: 0,
  updated_at: '2026-12-01T10:00:00Z',
  stages: [
    stage('s1', 'Ny lead', 'open', 0),
    stage('s2', 'Kontaktad', 'open', 1),
    stage('s3', 'Vunnen', 'won', 2),
    stage('s4', 'Förlorad', 'lost', 3),
  ],
};

function handlers(extra: Record<string, (init?: RequestInit) => Response> = {}) {
  return {
    [`GET ${BASE}`]: () => Response.json({ pipelines: [PIPELINE] }),
    [`GET ${BASE}/deal-counts`]: () => Response.json({ counts: { s2: 3 } }),
    ...extra,
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('PipelinesSettingsPage', () => {
  it('lists the stages with category, probability and deal counts', async () => {
    signedInMember('production', handlers());
    const { container } = renderApp('/o/exempel/settings/pipelines');

    const card = await screen.findByRole('region', { name: 'Försäljning' });
    expect(within(card).getByText('Standardpipeline')).toBeInTheDocument();
    expect(within(card).getByRole('textbox', { name: 'Namn på steget Kontaktad' })).toHaveValue(
      'Kontaktad',
    );
    const row = within(card)
      .getByRole('textbox', { name: 'Namn på steget Kontaktad' })
      .closest('tr')!;
    expect(within(row).getByText('3')).toBeInTheDocument();
    await expectNoA11yViolations(container);
  });

  it('renames a stage with its concurrency token', async () => {
    const patch = vi.fn(() => Response.json({ stage: {} }));
    signedInMember('production', handlers({ [`PATCH ${BASE}/p1/stages/s2`]: patch }));
    renderApp('/o/exempel/settings/pipelines');

    const input = await screen.findByRole('textbox', { name: 'Namn på steget Kontaktad' });
    fireEvent.change(input, { target: { value: 'Het lead' } });
    fireEvent.blur(input);

    await waitFor(() => expect(patch).toHaveBeenCalled());
    const [init] = patch.mock.calls[0] as unknown as [RequestInit];
    expect(JSON.parse(init.body as string)).toEqual({
      name: 'Het lead',
      expected_updated_at: '2026-12-01T10:00:01Z',
    });
  });

  it('asks where the deals go before removing a stage that has deals', async () => {
    const remove = vi.fn(() => Response.json({ moved: 3 }));
    signedInMember(
      'production',
      handlers({ [`DELETE ${BASE}/p1/stages/s2?move_to_stage_id=s1`]: remove }),
    );
    renderApp('/o/exempel/settings/pipelines');

    fireEvent.click(await screen.findByRole('button', { name: 'Ta bort steget Kontaktad' }));
    const dialog = await screen.findByRole('dialog', { name: 'Ta bort steget Kontaktad?' });
    const confirm = within(dialog).getByRole('button', { name: 'Ta bort steg' });
    expect(confirm).toBeDisabled();
    const select = within(dialog).getByLabelText('3 affärer ligger i detta steg. Flytta dem till:');
    expect(within(select).queryByRole('option', { name: 'Kontaktad' })).toBeNull();
    fireEvent.change(select, { target: { value: 's1' } });
    fireEvent.click(confirm);

    await waitFor(() => expect(remove).toHaveBeenCalled());
  });

  it('shows the stages without edit controls to a member', async () => {
    signedInMember('production', {
      ...handlers(),
      'GET /api/o/exempel/context': () =>
        Response.json({
          ...TEST_ORG,
          membership: { role: 'member', title: null },
          permissions: TEST_ORG.permissions.filter((p) => p !== 'org.settings.update'),
        }),
    });
    renderApp('/o/exempel/settings/pipelines');

    const card = await screen.findByRole('region', { name: 'Försäljning' });
    expect(within(card).getByText('Kontaktad')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Ny pipeline' })).toBeNull();
    expect(within(card).queryByRole('textbox')).toBeNull();
    expect(within(card).queryByRole('button', { name: /Ta bort/ })).toBeNull();
  });
});
