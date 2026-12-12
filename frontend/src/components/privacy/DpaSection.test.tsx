import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { DpaStatus } from '@/api/dpa';
import { DPA } from '@/legal/documents';
import { renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

const SETTINGS = {
  default_legal_basis: 'legitimate_interest',
  lia_text: null,
  lia_updated_at: null,
  lia_updated_by: null,
  privacy_notice_url: null,
  stale_after_months: 24,
};

const NOT_ACCEPTED: DpaStatus = {
  gdpr_role: 'customer_controller',
  current_version: DPA.version,
  accepted_version: null,
  accepted_at: null,
  accepted_by_name: null,
  signatory_title: null,
  state: 'not_accepted',
};

const ACCEPTED: DpaStatus = {
  ...NOT_ACCEPTED,
  accepted_version: DPA.version,
  accepted_at: '2026-12-11T09:30:00+00:00',
  accepted_by_name: 'Åsa Öberg',
  signatory_title: 'Ordförande',
  state: 'accepted',
};

const MEMBER = () =>
  Response.json({
    ...TEST_ORG,
    membership: { role: 'member', title: null },
    permissions: TEST_ORG.permissions.filter((p) => p !== 'org.settings.update'),
  });

function show(dpa: DpaStatus, extra: Parameters<typeof signedInMember>[1] = {}) {
  const fetch = signedInMember('production', {
    'GET /api/o/exempel/settings/privacy': () => Response.json({ settings: SETTINGS }),
    'GET /api/o/exempel/settings/privacy/dpa': () => Response.json({ dpa }),
    ...extra,
  });
  renderApp('/o/exempel/settings/privacy');
  return fetch;
}

/** The section once its status has loaded (its state line is a status). */
async function section() {
  const region = await screen.findByRole('region', { name: 'Personuppgiftsbiträdesavtal' });
  await within(region).findByRole('status');
  return region;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('DpaSection', () => {
  it('lets an admin accept the shown version with a role and the authority confirmation', async () => {
    const post = vi.fn(() => Response.json({ dpa: ACCEPTED }));
    show(NOT_ACCEPTED, { 'POST /api/o/exempel/settings/privacy/dpa/accept': post });

    const region = await section();
    expect(within(region).getByText(/inte godkänt än/)).toBeInTheDocument();
    // The document itself, rendered from docs/legal/.
    expect(
      within(region).getByRole('heading', { name: 'Personuppgiftsbiträdesavtal för Älgamo CRM' }),
    ).toBeInTheDocument();

    const button = within(region).getByRole('button', { name: 'Godkänn avtalet' });
    expect(button).toBeDisabled();
    fireEvent.change(within(region).getByLabelText('Din roll i organisationen'), {
      target: { value: ' Ordförande ' },
    });
    expect(button).toBeDisabled();
    fireEvent.click(
      within(region).getByRole('checkbox', {
        name: 'Jag har behörighet att godkänna avtalet för organisationen',
      }),
    );
    fireEvent.click(button);

    await waitFor(() => expect(post).toHaveBeenCalled());
    const [init] = post.mock.calls[0] as unknown as [RequestInit];
    expect(JSON.parse(String(init.body))).toEqual({
      version: DPA.version,
      signatory_title: 'Ordförande',
      has_authority: true,
    });
    expect(await within(region).findByText(/Godkänt: version 1\.0 av Åsa Öberg/)).toBeVisible();
    expect(within(region).queryByRole('button', { name: 'Godkänn avtalet' })).toBeNull();
  });

  it('shows the server error when the version changed under the page', async () => {
    show(NOT_ACCEPTED, {
      'POST /api/o/exempel/settings/privacy/dpa/accept': () =>
        Response.json({ error: { code: 'dpa_version_mismatch' } }, { status: 409 }),
    });
    const region = await section();
    fireEvent.change(within(region).getByLabelText('Din roll i organisationen'), {
      target: { value: 'VD' },
    });
    fireEvent.click(within(region).getByRole('checkbox'));
    fireEvent.click(within(region).getByRole('button', { name: 'Godkänn avtalet' }));
    expect(await within(region).findByRole('alert')).toHaveTextContent(/Avtalet har uppdaterats/);
  });

  it('asks for the new version when an older one is accepted', async () => {
    show({ ...ACCEPTED, accepted_version: '0.9', current_version: '1.0', state: 'new_version' });
    const region = await section();
    expect(within(region).getByText('Ny version att godkänna (version 1.0).')).toBeVisible();
    expect(within(region).getByText(/Tidigare godkänt: version 0\.9/)).toBeVisible();
    expect(within(region).getByRole('button', { name: 'Godkänn avtalet' })).toBeInTheDocument();
  });

  it('lets members read but not accept', async () => {
    show(NOT_ACCEPTED, { 'GET /api/o/exempel/context': MEMBER });
    const region = await section();
    expect(
      within(region).getByText('Organisationens administratörer godkänner avtalet.'),
    ).toBeVisible();
    expect(within(region).queryByRole('button', { name: 'Godkänn avtalet' })).toBeNull();
  });

  it('has nothing to accept for a controller_self organization', async () => {
    show({ ...NOT_ACCEPTED, gdpr_role: 'controller_self', state: 'not_applicable' });
    const region = await section();
    expect(
      within(region).getByText(
        'Ej tillämpligt – organisationen är personuppgiftsansvarig för egen räkning.',
      ),
    ).toBeVisible();
    expect(within(region).queryByRole('button')).toBeNull();
    expect(within(region).queryByRole('heading', { level: 1 })).toBeNull();
  });
});
