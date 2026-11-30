import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

const INVITATIONS = '/api/o/exempel/invitations';
const LINK = 'http://localhost:5173/invite/hemlig-token';

function invitation(overrides: Record<string, unknown> = {}) {
  return {
    id: 'i1',
    email: 'ny.medlem@example.com',
    role: 'read_only',
    message: null,
    require_email_match: true,
    expires_at: '2026-12-15T10:00:00+00:00',
    created_at: '2026-12-01T10:00:00+00:00',
    created_by: { id: 'u1', name: 'Anna Berg', active: true },
    state: 'pending',
    ...overrides,
  };
}

function bodyOf(init: RequestInit | undefined) {
  return init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : undefined;
}

function page(extra: Record<string, (init?: RequestInit) => Response> = {}) {
  return signedInMember('production', {
    'GET /api/o/exempel/members?status=active': () => Response.json({ members: [] }),
    [`GET ${INVITATIONS}`]: () => Response.json({ invitations: [] }),
    ...extra,
  });
}

async function openDialog() {
  renderApp('/o/exempel/settings/members');
  fireEvent.click(await screen.findByRole('button', { name: 'Bjud in medlem' }));
  return screen.getByRole('dialog', { name: 'Bjud in medlem' });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('InviteDialog', () => {
  it('creates an invitation and shows the link once with the sharing options', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
    const fetchMock = page({
      [`POST ${INVITATIONS}`]: () =>
        Response.json({ invitation: invitation({ message: 'Välkommen!' }), url: LINK }),
    });
    const dialog = await openDialog();

    expect(within(dialog).getByRole('radio', { name: /Ägare/ })).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText('E-postadress'), {
      target: { value: 'ny.medlem@example.com' },
    });
    fireEvent.click(within(dialog).getByRole('radio', { name: /Läsare/ }));
    fireEvent.change(within(dialog).getByLabelText('Meddelande'), {
      target: { value: 'Välkommen!' },
    });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Skapa inbjudningslänk' }));

    expect(await within(dialog).findByDisplayValue(LINK)).toBeInTheDocument();
    const post = fetchMock.mock.calls.find(
      ([url, init]) => url === INVITATIONS && init?.method === 'POST',
    );
    expect(bodyOf(post?.[1])).toEqual({
      email: 'ny.medlem@example.com',
      role: 'read_only',
      message: 'Välkommen!',
      require_email_match: true,
      replace: false,
    });
    const mail = within(dialog).getByRole('link', { name: 'Öppna i e-post' });
    expect(mail.getAttribute('href')).toMatch(
      /^mailto:ny\.medlem@example\.com\?subject=Inbjudan%20till%20Exempel%20F%C3%B6rening/,
    );
    expect(mail.getAttribute('href')).toContain(encodeURIComponent(LINK));

    fireEvent.click(within(dialog).getByRole('button', { name: 'Kopiera länk' }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(LINK));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Kopiera meddelande' }));
    await waitFor(() =>
      expect(writeText).toHaveBeenLastCalledWith(expect.stringContaining('Välkommen!')),
    );
  });

  it('says when the address is already a member', async () => {
    page({
      [`POST ${INVITATIONS}`]: () =>
        Response.json(
          { error: { code: 'already_member', email: 'redan@example.com' } },
          { status: 409 },
        ),
    });
    const dialog = await openDialog();

    fireEvent.change(within(dialog).getByLabelText('E-postadress'), {
      target: { value: 'Redan@example.com' },
    });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Skapa inbjudningslänk' }));

    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'redan@example.com är redan medlem.',
    );
  });

  it('asks before replacing a pending invitation', async () => {
    const fetchMock = page({
      [`POST ${INVITATIONS}`]: (init) =>
        bodyOf(init)?.replace
          ? Response.json({ invitation: invitation(), url: LINK })
          : Response.json(
              { error: { code: 'pending_invitation', email: 'ny.medlem@example.com' } },
              { status: 409 },
            ),
    });
    const dialog = await openDialog();
    fireEvent.change(within(dialog).getByLabelText('E-postadress'), {
      target: { value: 'ny.medlem@example.com' },
    });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Skapa inbjudningslänk' }));

    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'Det finns redan en väntande inbjudan till ny.medlem@example.com. Ersätt den med en ny?',
    );
    fireEvent.click(within(dialog).getByRole('button', { name: 'Ersätt inbjudan' }));

    expect(await within(dialog).findByDisplayValue(LINK)).toBeInTheDocument();
    const posts = fetchMock.mock.calls.filter(
      ([url, init]) => url === INVITATIONS && init?.method === 'POST',
    );
    expect(posts.map(([, init]) => bodyOf(init)?.replace)).toEqual([false, true]);
  });
});

describe('PendingInvitationsSection', () => {
  it('lists invitations and rotates a link', async () => {
    page({
      [`GET ${INVITATIONS}`]: () =>
        Response.json({
          invitations: [
            invitation(),
            invitation({
              id: 'i2',
              email: 'gammal@example.com',
              state: 'revoked',
              created_by: { id: 'u9', name: 'Sara Nordström', active: false },
            }),
          ],
        }),
      [`POST ${INVITATIONS}/i1/rotate`]: () =>
        Response.json({ invitation: invitation(), url: `${LINK}-ny` }),
    });
    renderApp('/o/exempel/settings/members');

    const row = (await screen.findByText('ny.medlem@example.com')).closest('tr')!;
    expect(within(row).getByText('Läsare')).toBeInTheDocument();
    expect(within(row).getByText('Väntar')).toBeInTheDocument();
    const revoked = screen.getByText('gammal@example.com').closest('tr')!;
    expect(within(revoked).getByText('Sara Nordström (inaktiv)')).toBeInTheDocument();
    expect(within(revoked).queryByRole('button', { name: /Återkalla/ })).not.toBeInTheDocument();

    fireEvent.click(
      within(row).getByRole('button', { name: 'Skapa ny länk för ny.medlem@example.com' }),
    );

    const dialog = await screen.findByRole('dialog', {
      name: 'Ny länk till ny.medlem@example.com',
    });
    expect(within(dialog).getByDisplayValue(`${LINK}-ny`)).toBeInTheDocument();
  });

  it('is hidden from members without members.invite', async () => {
    page({
      'GET /api/o/exempel/context': () =>
        Response.json({ ...TEST_ORG, permissions: ['records.read', 'members.read'] }),
    });
    renderApp('/o/exempel/settings/members');

    expect(await screen.findByText('Inga medlemmar.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Bjud in medlem' })).not.toBeInTheDocument();
    expect(screen.queryByText('Väntande inbjudningar')).not.toBeInTheDocument();
  });
});
