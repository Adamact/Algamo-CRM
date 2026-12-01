import { fireEvent, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { renderApp, signedInMember } from '@/test/renderApp';

const ACCOUNT = 'GET /api/o/exempel/mail/account';

function card(state: string, extra: Record<string, unknown> = {}) {
  return {
    state,
    linked_here: state === 'connected',
    account:
      state === 'not_connected'
        ? null
        : {
            id: 'acc-1',
            provider: 'microsoft',
            email_address: 'konto@exempel.example',
            status: 'active',
            last_synced_at: null,
          },
    ...extra,
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('ConnectionCard', () => {
  it('offers to connect and explains that the CRM never sends', async () => {
    signedInMember('production', { [ACCOUNT]: () => Response.json(card('not_connected')) });
    renderApp('/o/exempel/settings/email');

    expect(await screen.findByRole('button', { name: 'Anslut Outlook' })).toBeInTheDocument();
    expect(screen.getByText('Inte ansluten')).toBeInTheDocument();
    expect(
      screen.getByText('Aldrig skicka e-post – det gör du själv i Outlook'),
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'E-post' })).toHaveAttribute('aria-current', 'page');
  });

  it('shows the connected address', async () => {
    signedInMember('production', { [ACCOUNT]: () => Response.json(card('connected')) });
    renderApp('/o/exempel/settings/email');

    expect(await screen.findByText('konto@exempel.example')).toBeInTheDocument();
    expect(screen.getByText('Ansluten')).toBeInTheDocument();
    expect(screen.getByText('Inte än')).toBeInTheDocument();
  });

  it('uses a mailbox connected in another organization after an explicit click', async () => {
    const fetch = signedInMember('production', {
      [ACCOUNT]: () => Response.json(card('connected_elsewhere')),
      'POST /api/o/exempel/mail/links': () => Response.json(card('connected')),
    });
    renderApp('/o/exempel/settings/email');

    expect(
      await screen.findByText(
        'Du har redan anslutit konto@exempel.example. Vill du använda den även i Exempel Förening?',
      ),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Använd i Exempel Förening' }));

    expect(await screen.findByText('Ansluten')).toBeInTheDocument();
    expect(fetch).toHaveBeenCalledWith(
      '/api/o/exempel/mail/links',
      expect.objectContaining({ method: 'POST' }),
    );
  });

  it('explains a refused connection in Swedish', async () => {
    signedInMember('production', { [ACCOUNT]: () => Response.json(card('not_connected')) });
    renderApp('/o/exempel/settings/email?mail_error=send_scope');

    expect(
      await screen.findByText(
        'Appen har fått behörighet att skicka e-post, vilket Älgamo CRM inte tillåter. Be din IT-administratör ta bort behörigheten och försök igen.',
      ),
    ).toBeInTheDocument();
  });

  it('asks before replacing the connected mailbox', async () => {
    signedInMember('production', { [ACCOUNT]: () => Response.json(card('connected')) });
    renderApp('/o/exempel/settings/email?mail_error=replace_required');

    expect(
      await screen.findByText('Ersätt anslutningen till konto@exempel.example?'),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Ersätt' })).toBeInTheDocument();
  });

  it('confirms a new connection with a toast', async () => {
    signedInMember('production', { [ACCOUNT]: () => Response.json(card('connected')) });
    const { router } = renderApp('/o/exempel/settings/email?mail=connected');

    expect(
      await screen.findByText('Outlook är anslutet: konto@exempel.example'),
    ).toBeInTheDocument();
    expect(router.state.location.search).toBe('');
  });
});
