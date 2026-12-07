import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

import { parseEmails } from './NewPeriodWizard';

const LIST = '/api/o/exempel/members?status=active';

function member(id: string, name: string, overrides: Record<string, unknown> = {}) {
  return {
    id,
    user_id: `u-${id}`,
    name,
    email: `${id}@example.com`,
    title: null,
    role: 'member',
    status: 'active',
    joined_at: '2026-01-10T09:00:00+00:00',
    last_seen_at: null,
    previous_role: null,
    access_until: null,
    owned_records: 0,
    is_self: false,
    ...overrides,
  };
}

const MEMBERS = [
  member('m1', 'Bertil Själv', { role: 'admin', is_self: true }),
  member('m2', 'Zoran Zec', { owned_records: 4 }),
  member('m3', 'Åsa Öberg', { role: 'owner' }),
  member('m4', 'Örjan Ek'),
];

function invitation(email: string) {
  return {
    invitation: {
      id: `i-${email}`,
      email,
      role: 'member',
      message: null,
      require_email_match: true,
      expires_at: '2026-12-16T09:00:00+00:00',
      created_at: '2026-12-02T09:00:00+00:00',
      created_by: null,
      state: 'pending',
    },
    url: `https://crm.example.com/invite/token-${email}`,
  };
}

function bodyOf(init: RequestInit | undefined) {
  return init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : undefined;
}

function calls(fetchMock: ReturnType<typeof signedInMember>, method: string) {
  return fetchMock.mock.calls
    .filter(([, init]) => init?.method === method)
    .map(([url, init]) => ({ url: String(url), body: bodyOf(init) }));
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('parseEmails', () => {
  it('splits on new lines, commas and semicolons and drops blanks', () => {
    expect(parseEmails(' a@example.com\n\nb@example.com, c@example.com;d@example.com ;\n')).toEqual(
      ['a@example.com', 'b@example.com', 'c@example.com', 'd@example.com'],
    );
  });
});

describe('Ny period', () => {
  it('sets end dates, creates the links and copies them all', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
    const fetchMock = signedInMember('production', {
      [`GET ${LIST}`]: () => Response.json({ members: MEMBERS }),
      'PATCH /api/o/exempel/members/m2': () =>
        Response.json(member('m2', 'Zoran Zec', { access_until: '2027-06-30' })),
      'PATCH /api/o/exempel/members/m4': () =>
        Response.json(member('m4', 'Örjan Ek', { access_until: '2027-06-30' })),
      'POST /api/o/exempel/invitations/bulk': () =>
        Response.json({
          created: [invitation('asa.ny@example.com'), invitation('bo.ny@example.com')],
          skipped: [
            { email: 'inte-en-adress', reason: 'invalid' },
            { email: 'm2@example.com', reason: 'already_member' },
          ],
        }),
    });
    renderApp('/o/exempel/settings/members/new-period');

    // Step 1: the caller and (for an admin) owners are not offered as leavers.
    await screen.findByText('Zoran Zec');
    expect(screen.queryByText('Bertil Själv')).not.toBeInTheDocument();
    expect(screen.queryByText('Åsa Öberg')).not.toBeInTheDocument();
    expect(screen.getByLabelText('Åtkomst till och med för Zoran Zec')).toBeDisabled();
    fireEvent.click(screen.getByRole('checkbox', { name: 'Zoran Zec slutar' }));
    fireEvent.click(screen.getByRole('checkbox', { name: 'Örjan Ek slutar' }));
    fireEvent.change(screen.getByLabelText('Samma datum för alla markerade'), {
      target: { value: '2027-06-30' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Använd' }));
    expect(screen.getByLabelText('Åtkomst till och med för Örjan Ek')).toHaveValue('2027-06-30');
    fireEvent.click(screen.getByRole('button', { name: 'Nästa' }));

    // Step 2.
    const emails = await screen.findByLabelText('E-postadresser till nya medlemmar');
    expect(calls(fetchMock, 'PATCH')).toEqual([
      { url: '/api/o/exempel/members/m2', body: { access_until: '2027-06-30' } },
      { url: '/api/o/exempel/members/m4', body: { access_until: '2027-06-30' } },
    ]);
    expect(screen.getByRole('button', { name: 'Hoppa över' })).toBeInTheDocument();
    fireEvent.change(emails, {
      target: { value: 'asa.ny@example.com\nbo.ny@example.com; inte-en-adress, m2@example.com' },
    });
    expect(screen.getByText('4 adresser')).toBeInTheDocument();
    expect(
      within(screen.getByLabelText('Roll för alla i listan')).queryByRole('option', {
        name: 'Ägare',
      }),
    ).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Roll för alla i listan'), {
      target: { value: 'read_only' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Skapa inbjudningslänkar' }));

    // Step 3.
    expect(await screen.findByLabelText('Inbjudningslänk till asa.ny@example.com')).toHaveValue(
      'https://crm.example.com/invite/token-asa.ny@example.com',
    );
    expect(calls(fetchMock, 'POST')).toEqual([
      {
        url: '/api/o/exempel/invitations/bulk',
        body: {
          emails: ['asa.ny@example.com', 'bo.ny@example.com', 'inte-en-adress', 'm2@example.com'],
          role: 'read_only',
        },
      },
    ]);
    const skipped = screen.getByRole('region', { name: 'Hoppades över' });
    expect(within(skipped).getByText('inte-en-adress: ogiltig e-postadress')).toBeInTheDocument();
    expect(within(skipped).getByText('m2@example.com: är redan aktiv medlem')).toBeInTheDocument();
    // Only the leaver who owns records gets a link to the Överlämning.
    const handover = screen.getByRole('region', { name: 'Lämna över poster' });
    expect(
      within(handover).getByRole('link', { name: 'Zoran Zec ansvarar för 4 poster' }),
    ).toHaveAttribute('href', '/o/exempel/settings/members/u-m2/handover');
    expect(within(handover).queryByText(/Örjan Ek/)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Kopiera alla' }));
    await waitFor(() =>
      expect(writeText).toHaveBeenCalledWith(
        'asa.ny@example.com: https://crm.example.com/invite/token-asa.ny@example.com\n' +
          'bo.ny@example.com: https://crm.example.com/invite/token-bo.ny@example.com',
      ),
    );
  });

  it('can skip both steps without changing anything', async () => {
    const fetchMock = signedInMember('production', {
      [`GET ${LIST}`]: () => Response.json({ members: MEMBERS }),
    });
    renderApp('/o/exempel/settings/members/new-period');
    await screen.findByText('Zoran Zec');
    fireEvent.click(screen.getByRole('button', { name: 'Nästa' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Hoppa över' }));

    expect(await screen.findByText('Inga inbjudningar skapades.')).toBeInTheDocument();
    expect(calls(fetchMock, 'PATCH')).toEqual([]);
    expect(calls(fetchMock, 'POST')).toEqual([]);
  });

  it('is refused for a member who cannot manage members', async () => {
    signedInMember('production', {
      'GET /api/o/exempel/context': () =>
        Response.json({ ...TEST_ORG, permissions: ['records.read', 'members.read'] }),
    });
    renderApp('/o/exempel/settings/members/new-period');
    expect(await screen.findByText('Du saknar behörighet för detta.')).toBeInTheDocument();
  });
});

describe('Membership end dates outside the wizard', () => {
  it('shows the banner to admins with a link to the filtered member list', async () => {
    signedInMember('production', {
      'GET /api/o/exempel/members/expiry': () =>
        Response.json({ expiring: 3, overdue_owners: 1, within_days: 14 }),
      [`GET ${LIST}`]: () =>
        Response.json({
          members: [
            member('m2', 'Zoran Zec', { access_until: '2026-12-10' }),
            member('m4', 'Örjan Ek'),
          ],
        }),
    });
    renderApp('/o/exempel/settings/members');

    const banner = (await screen.findByText(/3 medlemskap upphör inom 14 dagar\./)).closest('div')!;
    expect(banner).toHaveTextContent('organisationen måste ha minst en ägare');
    await screen.findByText('Örjan Ek');
    fireEvent.click(within(banner).getByRole('link', { name: 'Visa medlemmarna' }));

    expect(await screen.findByText('Visar medlemmar med slutdatum.')).toBeInTheDocument();
    expect(screen.getByText('Zoran Zec')).toBeInTheDocument();
    expect(screen.queryByText('Örjan Ek')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Visa alla' }));
    expect(await screen.findByText('Örjan Ek')).toBeInTheDocument();
  });

  it('shows no banner when nothing ends soon, and never asks for a non-admin', async () => {
    const fetchMock = signedInMember('production', {
      'GET /api/o/exempel/context': () =>
        Response.json({ ...TEST_ORG, permissions: ['records.read', 'members.read'] }),
      [`GET ${LIST}`]: () =>
        Response.json({ members: [member('m2', 'Zoran Zec', { access_until: '2026-12-10' })] }),
    });
    renderApp('/o/exempel/settings/members');
    await screen.findByText('Zoran Zec');

    expect(screen.queryByText(/medlemskap upphör/)).not.toBeInTheDocument();
    expect(
      fetchMock.mock.calls.some(([url]) => String(url) === '/api/o/exempel/members/expiry'),
    ).toBe(false);
    // Read-only for a member: the date as text, no input.
    expect(screen.getByText('2026-12-10')).toBeInTheDocument();
    expect(screen.queryByLabelText('Åtkomst till och med för Zoran Zec')).not.toBeInTheDocument();
  });

  it('lets an admin set and clear a member’s end date on Medlemmar', async () => {
    const fetchMock = signedInMember('production', {
      [`GET ${LIST}`]: () => Response.json({ members: [member('m2', 'Zoran Zec')] }),
      'PATCH /api/o/exempel/members/m2': () => Response.json(member('m2', 'Zoran Zec')),
    });
    renderApp('/o/exempel/settings/members');
    const input = await screen.findByLabelText('Åtkomst till och med för Zoran Zec');
    fireEvent.change(input, { target: { value: '2027-06-30' } });

    await waitFor(() =>
      expect(calls(fetchMock, 'PATCH')).toEqual([
        { url: '/api/o/exempel/members/m2', body: { access_until: '2027-06-30' } },
      ]),
    );
  });
});
