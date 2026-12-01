import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { renderApp, signedInMember } from '@/test/renderApp';

const ACCOUNT = 'GET /api/o/exempel/mail/account';

function card(state: string, extra: Record<string, unknown> = {}) {
  return {
    state,
    linked_here: state === 'connected' || state === 'needs_reauth',
    link_id: state === 'connected' || state === 'needs_reauth' ? 'link-1' : null,
    needs_reauth: state === 'needs_reauth',
    account:
      state === 'not_connected'
        ? null
        : {
            id: 'acc-1',
            provider: 'microsoft',
            email_address: 'konto@exempel.example',
            status: state === 'needs_reauth' ? 'needs_reauth' : 'active',
            status_reason: null,
            last_synced_at: null,
          },
    ...extra,
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('mailbox lifecycle (#70)', () => {
  it('stops using the mailbox in this organization after a confirmation', async () => {
    const fetch = signedInMember('production', {
      [ACCOUNT]: () => Response.json(card('connected')),
      'POST /api/o/exempel/mail/links/link-1/unlink': () =>
        Response.json(card('connected_elsewhere')),
    });
    renderApp('/o/exempel/settings/email');

    fireEvent.click(
      await screen.findByRole('button', { name: 'Sluta använda i Exempel Förening' }),
    );
    const dialog = screen.getByRole('alertdialog', {
      name: 'Sluta använda Outlook i Exempel Förening?',
    });
    fireEvent.click(
      within(dialog).getByRole('button', { name: 'Sluta använda i Exempel Förening' }),
    );

    expect(
      await screen.findByText('Din brevlåda används inte längre i Exempel Förening.'),
    ).toBeInTheDocument();
    expect(fetch).toHaveBeenCalledWith(
      '/api/o/exempel/mail/links/link-1/unlink',
      expect.objectContaining({ method: 'POST' }),
    );
  });

  it('cancelling the disconnect changes nothing', async () => {
    const fetch = signedInMember('production', {
      [ACCOUNT]: () => Response.json(card('connected')),
    });
    renderApp('/o/exempel/settings/email');

    fireEvent.click(await screen.findByRole('button', { name: 'Koppla från Outlook' }));
    expect(screen.getByRole('alertdialog', { name: 'Koppla från Outlook?' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Avbryt' }));

    await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument());
    expect(fetch).not.toHaveBeenCalledWith(
      '/api/o/exempel/mail/account/disconnect',
      expect.anything(),
    );
  });

  it('disconnects and links to removing the consent at Microsoft', async () => {
    signedInMember('production', {
      [ACCOUNT]: () => Response.json(card('connected')),
      'POST /api/o/exempel/mail/account/disconnect': () => Response.json(card('not_connected')),
    });
    renderApp('/o/exempel/settings/email');

    fireEvent.click(await screen.findByRole('button', { name: 'Koppla från Outlook' }));
    const dialog = screen.getByRole('alertdialog', { name: 'Koppla från Outlook?' });
    expect(within(dialog).getByText(/Älgamo CRM slutar läsa din e-post/)).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Koppla från Outlook' }));

    expect(
      await screen.findByText('Vill du också ta bort appens behörighet hos Microsoft?'),
    ).toBeInTheDocument();
    expect(
      screen.getByRole('link', { name: 'Jobb- eller skolkonto (myapps.microsoft.com)' }),
    ).toHaveAttribute('href', 'https://myapps.microsoft.com');
    expect(
      screen.getByRole('link', { name: 'Personligt konto (account.live.com)' }),
    ).toHaveAttribute('href', 'https://account.live.com/consent/Manage');
  });

  it('shows the re-authentication banner to the mailbox owner', async () => {
    signedInMember('production', { [ACCOUNT]: () => Response.json(card('needs_reauth')) });
    renderApp('/o/exempel');

    expect(
      await screen.findByText(
        'Din Outlook-anslutning behöver förnyas för att utkast och synkning ska fungera.',
      ),
    ).toBeInTheDocument();
  });

  it('shows no banner when the connection works', async () => {
    signedInMember('production', { [ACCOUNT]: () => Response.json(card('connected')) });
    renderApp('/o/exempel/settings/email');

    expect(await screen.findByText('konto@exempel.example')).toBeInTheDocument();
    expect(screen.queryByText(/behöver förnyas för att utkast/)).not.toBeInTheDocument();
  });
});
