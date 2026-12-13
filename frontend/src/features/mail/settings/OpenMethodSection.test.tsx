import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { renderApp, signedInMember } from '@/test/renderApp';

const PREFERENCES = '/api/o/exempel/mail/preferences';

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('OpenMethodSection (#75)', () => {
  it('shows the member’s choice and saves a new one', async () => {
    const saved: unknown[] = [];
    signedInMember('production', {
      'GET /api/o/exempel/mail/account': () =>
        Response.json({ state: 'not_connected', linked_here: false, account: null }),
      [`GET ${PREFERENCES}`]: () => Response.json({ default_open_method: 'outlook_web' }),
      [`PUT ${PREFERENCES}`]: (init) => {
        const body = JSON.parse(String(init?.body)) as { default_open_method: string };
        saved.push(body);
        return Response.json(body);
      },
    });
    renderApp('/o/exempel/settings/email');

    const section = await screen.findByRole('region', { name: 'Öppna utkast i' });
    expect(
      within(section).getByText('Så öppnas e-postutkast som du förbereder i Exempel Förening.'),
    ).toBeInTheDocument();
    expect(within(section).getByRole('radio', { name: 'Outlook på webben' })).toBeChecked();
    expect(
      within(section).getByRole('radio', { name: 'Mitt e-postprogram (mailto)' }),
    ).not.toBeChecked();

    fireEvent.click(within(section).getByRole('radio', { name: 'Outlook på datorn (.eml-fil)' }));
    await waitFor(() => expect(saved).toEqual([{ default_open_method: 'eml' }]));
    expect(await screen.findByText('Sparat')).toBeInTheDocument();
    expect(
      within(section).getByRole('radio', { name: 'Outlook på datorn (.eml-fil)' }),
    ).toBeChecked();
  });

  it('says so when the choice could not be saved', async () => {
    signedInMember('production', {
      [`GET ${PREFERENCES}`]: () => Response.json({ default_open_method: 'eml' }),
      [`PUT ${PREFERENCES}`]: () =>
        Response.json({ error: { code: 'internal_error', request_id: 'r' } }, { status: 500 }),
    });
    renderApp('/o/exempel/settings/email');

    const section = await screen.findByRole('region', { name: 'Öppna utkast i' });
    fireEvent.click(within(section).getByRole('radio', { name: 'Outlook på webben' }));
    expect(await within(section).findByRole('alert')).toHaveTextContent('Något gick fel');
    await waitFor(() =>
      expect(
        within(section).getByRole('radio', { name: 'Outlook på datorn (.eml-fil)' }),
      ).toBeChecked(),
    );
  });

  it('offers Gmail, Outlook and the member’s own mail program and explains Gmail (#124)', async () => {
    const saved: unknown[] = [];
    signedInMember('production', {
      // A member who signed in with Google gets Gmail by default (the server decides).
      [`GET ${PREFERENCES}`]: () => Response.json({ default_open_method: 'gmail' }),
      [`PUT ${PREFERENCES}`]: (init) => {
        const body = JSON.parse(String(init?.body)) as { default_open_method: string };
        saved.push(body);
        return Response.json(body);
      },
    });
    renderApp('/o/exempel/settings/email');

    const section = await screen.findByRole('region', { name: 'Öppna utkast i' });
    expect(within(section).getByRole('radio', { name: 'Gmail' })).toBeChecked();
    expect(within(section).getByRole('radio', { name: 'Outlook på webben' })).not.toBeChecked();
    expect(
      within(section).getByRole('radio', { name: 'Mitt e-postprogram (mailto)' }),
    ).not.toBeChecked();
    expect(within(section).getByText(/byta konto i Gmail/)).toBeInTheDocument();

    fireEvent.click(within(section).getByRole('radio', { name: 'Mitt e-postprogram (mailto)' }));
    await waitFor(() => expect(saved).toEqual([{ default_open_method: 'mailto' }]));
    await waitFor(() =>
      expect(within(section).queryByText(/byta konto i Gmail/)).not.toBeInTheDocument(),
    );
  });
});
