import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { renderApp, signedInMember } from '@/test/renderApp';

const IMAP = '/api/o/exempel/mail/imap';
type Json = Record<string, unknown>;

const NOT_CONNECTED = {
  state: 'not_connected',
  linked_here: false,
  link_id: null,
  needs_reauth: false,
  sync_enabled: false,
  account: null,
  sync: null,
};

function connected(extra: Json = {}, account: Json = {}) {
  return {
    state: 'connected',
    linked_here: true,
    link_id: 'link-9',
    needs_reauth: false,
    sync_enabled: true,
    account: {
      id: 'acc-9',
      provider: 'imap',
      email_address: 'saga.lund@example.com',
      host: 'imap.example.com',
      port: 993,
      username: 'saga.lund@example.com',
      drafts_folder: 'Utkast',
      sent_folder: 'Skickat',
      status: 'active',
      status_reason: null,
      auth_failed_at: null,
      last_synced_at: '2026-12-01T09:30:00Z',
      ...account,
    },
    sync: { status: 'ok', last_error: null, retry_after: null },
    ...extra,
  };
}

function fail(code: string, status = 422, details: Json = {}) {
  return () => Response.json({ error: { code, request_id: 'r', ...details } }, { status: status });
}

async function imapCard() {
  const title = await screen.findByRole('heading', { name: 'Anslut via IMAP' });
  return title.closest('section') as HTMLElement;
}

function fillForm(card: HTMLElement) {
  const field = (label: string) => within(card).getByLabelText(label);
  fireEvent.change(field('E-postadress'), { target: { value: 'saga.lund@example.com' } });
  fireEvent.change(field('IMAP-server'), { target: { value: 'imap.example.com' } });
  fireEvent.change(field('Användarnamn'), { target: { value: 'saga.lund@example.com' } });
  fireEvent.change(field('Lösenord eller applösenord'), { target: { value: 'hemligt-åäö' } });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('ImapCard (#126)', () => {
  it('shows the form with port 993, the no-SMTP promise and the folder refresh hint', async () => {
    signedInMember('production', { [`GET ${IMAP}`]: () => Response.json(NOT_CONNECTED) });
    renderApp('/o/exempel/settings/email');

    const card = await imapCard();
    expect(within(card).getByLabelText('Port')).toHaveValue(993);
    expect(within(card).getByLabelText('Lösenord eller applösenord')).toHaveAttribute(
      'type',
      'password',
    );
    expect(
      within(card).getByText('Vi använder aldrig SMTP och kan inte skicka mejl åt dig.'),
    ).toBeInTheDocument();
    expect(
      within(card).getByText(
        'Vissa e-postprogram visar nya utkast först när du uppdaterar mappen.',
      ),
    ).toBeInTheDocument();
    expect(within(card).getByText(/markeras inte automatiskt som/)).toBeInTheDocument();
  });

  it('connects after the server tested the login, and never shows the password again', async () => {
    const bodies: Json[] = [];
    signedInMember('production', {
      [`GET ${IMAP}`]: () => Response.json(NOT_CONNECTED),
      [`POST ${IMAP}`]: (init) => {
        bodies.push(JSON.parse(String(init?.body)) as Json);
        return Response.json(connected());
      },
    });
    renderApp('/o/exempel/settings/email');

    const card = await imapCard();
    fillForm(card);
    fireEvent.click(within(card).getByRole('button', { name: 'Anslut' }));

    expect(await within(card).findByText('saga.lund@example.com')).toBeInTheDocument();
    expect(within(card).getByText('imap.example.com:993')).toBeInTheDocument();
    expect(within(card).getByText(/^Senast synkad /)).toBeInTheDocument();
    expect(within(card).getByRole('button', { name: 'Synka nu' })).toBeInTheDocument();
    expect(within(card).queryByLabelText('Lösenord eller applösenord')).toBeNull();
    expect(bodies[0]).toEqual({
      email_address: 'saga.lund@example.com',
      host: 'imap.example.com',
      port: 993,
      username: 'saga.lund@example.com',
      password: 'hemligt-åäö',
      drafts_folder: null,
    });
  });

  it('says why a connection failed, in Swedish', async () => {
    let answer = fail('imap_auth_failed');
    signedInMember('production', {
      [`GET ${IMAP}`]: () => Response.json(NOT_CONNECTED),
      [`POST ${IMAP}`]: () => answer(),
    });
    renderApp('/o/exempel/settings/email');

    const card = await imapCard();
    fillForm(card);
    fireEvent.click(within(card).getByRole('button', { name: 'Anslut' }));
    expect(
      await within(card).findByText('Kunde inte logga in – kontrollera användarnamn och lösenord'),
    ).toBeInTheDocument();

    answer = () =>
      Response.json(
        { error: { code: 'imap_unreachable', request_id: 'r', port: 993 } },
        { status: 422 },
      );
    fireEvent.click(within(card).getByRole('button', { name: 'Anslut' }));
    expect(await within(card).findByText('Servern svarar inte på port 993')).toBeInTheDocument();

    answer = fail('mailbox_busy', 409);
    fireEvent.click(within(card).getByRole('button', { name: 'Anslut' }));
    expect(
      await within(card).findByText('Brevlådan synkas just nu. Vänta en stund och försök igen.'),
    ).toBeInTheDocument();
  });

  it('lets the member choose the Drafts folder when the server has none we know', async () => {
    const bodies: Json[] = [];
    signedInMember('production', {
      [`GET ${IMAP}`]: () => Response.json(NOT_CONNECTED),
      [`POST ${IMAP}`]: (init) => {
        const body = JSON.parse(String(init?.body)) as Json;
        bodies.push(body);
        if (!body.drafts_folder) {
          return Response.json(
            {
              error: {
                code: 'imap_drafts_folder_required',
                request_id: 'r',
                folders: ['Kladd', 'Mina utkast'],
              },
            },
            { status: 409 },
          );
        }
        return Response.json(connected({}, { drafts_folder: 'Mina utkast' }));
      },
    });
    renderApp('/o/exempel/settings/email');

    const card = await imapCard();
    fillForm(card);
    fireEvent.click(within(card).getByRole('button', { name: 'Anslut' }));
    const select = await within(card).findByLabelText('Mapp för utkast');
    // Nothing is chosen for the member.
    expect(select).toHaveValue('');
    expect(select).toBeRequired();
    expect(within(select).getByRole('option', { name: 'Kladd' })).toBeInTheDocument();
    fireEvent.change(select, { target: { value: 'Mina utkast' } });
    fireEvent.click(within(card).getByRole('button', { name: 'Anslut' }));

    expect(await within(card).findByText('imap.example.com:993')).toBeInTheDocument();
    expect(within(card).getByText('Mina utkast')).toBeInTheDocument();
    expect(bodies[1]?.drafts_folder).toBe('Mina utkast');
  });

  it('says so when no folder suits drafts', async () => {
    signedInMember('production', {
      [`GET ${IMAP}`]: () => Response.json(NOT_CONNECTED),
      [`POST ${IMAP}`]: () =>
        Response.json(
          { error: { code: 'imap_drafts_folder_required', request_id: 'r', folders: [] } },
          { status: 409 },
        ),
    });
    renderApp('/o/exempel/settings/email');

    const card = await imapCard();
    fillForm(card);
    fireEvent.click(within(card).getByRole('button', { name: 'Anslut' }));
    expect(await within(card).findByText(/Det finns ingen mapp som passar/)).toBeInTheDocument();
    expect(within(card).queryByLabelText('Mapp för utkast')).toBeNull();
  });

  it('asks for a new password after a failed sign-in, in the card and the banner', async () => {
    const reauth = connected(
      { state: 'needs_reauth', needs_reauth: true },
      { status: 'needs_reauth', status_reason: 'imap_auth_failed' },
    );
    const fetch = signedInMember('production', {
      [`GET ${IMAP}`]: () => Response.json(reauth),
      [`PUT ${IMAP}/password`]: () => Response.json(connected()),
    });
    renderApp('/o/exempel/settings/email');

    const card = await imapCard();
    expect(
      await screen.findAllByText('IMAP-inloggningen misslyckades – uppdatera lösenordet'),
    ).toHaveLength(2);
    fireEvent.change(within(card).getByLabelText('Lösenord eller applösenord'), {
      target: { value: 'nytt-lösen' },
    });
    fireEvent.click(within(card).getByRole('button', { name: 'Uppdatera lösenord' }));

    expect(await screen.findByText('Lösenordet är uppdaterat')).toBeInTheDocument();
    const call = fetch.mock.calls.find(([url]) => url === `${IMAP}/password`);
    expect(JSON.parse(String(call?.[1]?.body))).toEqual({ password: 'nytt-lösen' });
  });

  it('syncs now and disconnects after confirmation', async () => {
    let calls = 0;
    let current: Json = connected();
    signedInMember('production', {
      [`GET ${IMAP}`]: () => Response.json(current),
      [`POST ${IMAP}/sync`]: () => {
        calls += 1;
        return calls === 1 ? Response.json({ queued: true }) : fail('sync_rate_limited', 429)();
      },
      [`POST ${IMAP}/disconnect`]: () => {
        current = NOT_CONNECTED;
        return Response.json(NOT_CONNECTED);
      },
    });
    renderApp('/o/exempel/settings/email');

    const card = await imapCard();
    fireEvent.click(await within(card).findByRole('button', { name: 'Synka nu' }));
    expect(await screen.findByText('Synkningen har startat')).toBeInTheDocument();
    fireEvent.click(within(card).getByRole('button', { name: 'Synka nu' }));
    expect(await screen.findByText('Du kan synka en gång i minuten.')).toBeInTheDocument();

    fireEvent.click(within(card).getByRole('button', { name: 'Koppla från IMAP' }));
    const dialog = await screen.findByRole('alertdialog', { name: 'Koppla från IMAP?' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Koppla från IMAP' }));
    await waitFor(() => expect(within(card).getByLabelText('IMAP-server')).toBeInTheDocument());
  });
});
