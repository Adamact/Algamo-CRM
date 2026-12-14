import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

const SETTINGS = {
  default_legal_basis: 'legitimate_interest',
  lia_text: null,
  lia_updated_at: null,
  lia_updated_by: null,
  privacy_notice_url: null,
  stale_after_months: 24,
  retention_exempt_stage_ids: null as string[] | null,
  retention_exempt_company_statuses: null as string[] | null,
};

const stage = (id: string, name: string, category: string, position: number) => ({
  id,
  key: id,
  name,
  category,
  probability: null,
  color: null,
  position,
});

const PIPELINES = {
  pipelines: [
    {
      id: 'p1',
      name: 'Försäljning',
      kind: 'sales',
      is_default: true,
      currency: 'SEK',
      stages: [
        stage('s-ny', 'Ny', 'open', 0),
        stage('s-vunnen', 'Vunnen', 'won', 1),
        stage('s-forlorad', 'Förlorad', 'lost', 2),
      ],
    },
    {
      id: 'p2',
      name: 'Sponsring',
      kind: 'sponsorship',
      is_default: false,
      currency: 'SEK',
      stages: [stage('s-avtal', 'Avtal klart', 'won', 0)],
    },
  ],
};

const COMPANY_META = {
  entity_type: 'company',
  singular_key: 'entities.company.singular',
  definite_key: 'entities.company.definite',
  href_template: '/companies/{id}',
  ownable: null,
  fields: [
    {
      name: 'status',
      type: 'select',
      label_key: 'fields.company.status.label',
      group_key: null,
      editor: null,
      sortable: true,
      filterable: true,
      editable: true,
      default_visible: true,
      width: null,
      computed: false,
      options: [
        { value: 'lead', label: 'Lead', is_active: true },
        { value: 'customer', label: 'Kund', is_active: true },
        { value: 'partner', label: 'Partner', is_active: true },
      ],
    },
  ],
};

function exemptionRoutes(
  settings: typeof SETTINGS,
  put = vi.fn(() => Response.json({ settings })),
) {
  return {
    'GET /api/o/exempel/settings/privacy': () => Response.json({ settings }),
    'PUT /api/o/exempel/settings/privacy': put,
    'GET /api/o/exempel/pipelines': () => Response.json(PIPELINES),
    'GET /api/o/exempel/meta/company': () => Response.json(COMPANY_META),
  };
}

function sentBody(put: ReturnType<typeof vi.fn>): Record<string, unknown> {
  const [init] = put.mock.calls[0] as unknown as [RequestInit];
  return JSON.parse(String(init.body)) as Record<string, unknown>;
}

function checkbox(group: HTMLElement, name: string): HTMLInputElement {
  return within(group).getByRole('checkbox', { name }) as HTMLInputElement;
}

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

  it('shows the defaults for "Standard" and saves them as null', async () => {
    const put = vi.fn(() => Response.json({ settings: SETTINGS }));
    signedInMember('production', exemptionRoutes(SETTINGS, put));
    renderApp('/o/exempel/settings/privacy');

    const stages = await screen.findByRole('group', { name: 'Affärssteg' });
    expect(within(stages).getByRole('radio', { name: 'Standard – vunna affärer' })).toBeChecked();
    await within(stages).findByRole('checkbox', { name: 'Vunnen' });
    expect(checkbox(stages, 'Ny')).toBeChecked();
    expect(checkbox(stages, 'Ny')).toBeDisabled();
    expect(checkbox(stages, 'Vunnen')).toBeChecked();
    expect(checkbox(stages, 'Avtal klart')).toBeChecked();
    expect(checkbox(stages, 'Förlorad')).not.toBeChecked();
    expect(checkbox(stages, 'Förlorad')).toBeDisabled();
    expect(within(stages).getByRole('group', { name: 'Sponsring' })).toBeInTheDocument();
    const statuses = screen.getByRole('group', { name: 'Företagsstatus' });
    await within(statuses).findByRole('checkbox', { name: 'Kund' });
    expect(checkbox(statuses, 'Kund')).toBeChecked();
    expect(checkbox(statuses, 'Lead')).not.toBeChecked();

    fireEvent.click(screen.getByRole('button', { name: 'Spara' }));
    await waitFor(() => expect(put).toHaveBeenCalled());
    expect(sentBody(put)).toMatchObject({
      retention_exempt_stage_ids: null,
      retention_exempt_company_statuses: null,
    });
  });

  it('starts "Välj själv" from the defaults and saves the chosen stages and statuses', async () => {
    const put = vi.fn(() => Response.json({ settings: SETTINGS }));
    signedInMember('production', exemptionRoutes(SETTINGS, put));
    renderApp('/o/exempel/settings/privacy');

    const stages = await screen.findByRole('group', { name: 'Affärssteg' });
    await within(stages).findByRole('checkbox', { name: 'Vunnen' });
    fireEvent.click(within(stages).getByRole('radio', { name: 'Välj själv' }));
    expect(checkbox(stages, 'Vunnen')).toBeChecked();
    expect(checkbox(stages, 'Ny')).toBeDisabled();
    fireEvent.click(checkbox(stages, 'Förlorad'));
    fireEvent.click(checkbox(stages, 'Vunnen'));
    const statuses = screen.getByRole('group', { name: 'Företagsstatus' });
    await within(statuses).findByRole('checkbox', { name: 'Partner' });
    fireEvent.click(within(statuses).getByRole('radio', { name: 'Välj själv' }));
    fireEvent.click(checkbox(statuses, 'Partner'));

    fireEvent.click(screen.getByRole('button', { name: 'Spara' }));
    await waitFor(() => expect(put).toHaveBeenCalled());
    expect(sentBody(put)).toMatchObject({
      retention_exempt_stage_ids: ['s-avtal', 's-forlorad'],
      retention_exempt_company_statuses: ['customer', 'partner'],
    });
  });

  it('drops a chosen stage or status that no longer exists when saving', async () => {
    const put = vi.fn(() => Response.json({ settings: SETTINGS }));
    const stored = {
      ...SETTINGS,
      retention_exempt_stage_ids: ['s-forlorad', 's-borttaget'],
      retention_exempt_company_statuses: ['lead', 'borttagen'],
    };
    signedInMember('production', exemptionRoutes(stored, put));
    renderApp('/o/exempel/settings/privacy');

    const stages = await screen.findByRole('group', { name: 'Affärssteg' });
    await within(stages).findByRole('checkbox', { name: 'Förlorad' });
    expect(within(stages).getByRole('radio', { name: 'Välj själv' })).toBeChecked();
    expect(checkbox(stages, 'Förlorad')).toBeChecked();
    expect(checkbox(stages, 'Vunnen')).not.toBeChecked();
    await screen.findByRole('checkbox', { name: 'Lead' });

    fireEvent.click(screen.getByRole('button', { name: 'Spara' }));
    await waitFor(() => expect(put).toHaveBeenCalled());
    expect(sentBody(put)).toMatchObject({
      retention_exempt_stage_ids: ['s-forlorad'],
      retention_exempt_company_statuses: ['lead'],
    });
  });

  it('shows the exemptions read-only without the right to change settings', async () => {
    signedInMember('production', {
      ...exemptionRoutes(SETTINGS),
      'GET /api/o/exempel/context': () =>
        Response.json({ ...TEST_ORG, permissions: ['records.read', 'members.read'] }),
    });
    renderApp('/o/exempel/settings/privacy');

    const stages = await screen.findByRole('group', { name: 'Affärssteg' });
    await within(stages).findByRole('checkbox', { name: 'Vunnen' });
    expect(within(stages).getByRole('radio', { name: 'Välj själv' })).toBeDisabled();
    expect(screen.queryByRole('button', { name: 'Spara' })).not.toBeInTheDocument();
  });
});
