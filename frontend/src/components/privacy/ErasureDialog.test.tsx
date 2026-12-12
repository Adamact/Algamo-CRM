import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

const SETTINGS = {
  default_legal_basis: 'legitimate_interest',
  lia_text: 'Vår avvägning.',
  lia_updated_at: null,
  lia_updated_by: null,
  privacy_notice_url: null,
  stale_after_months: 24,
};

const COUNTS = {
  contacts: 1,
  email_addresses: 2,
  notes: 3,
  notes_to_review: 1,
  tasks: 4,
  tasks_kept: 0,
  files: 0,
  email_messages: 12,
  email_messages_shared: 5,
  email_drafts: 0,
  follow_ups: 0,
  deals_unlinked: 1,
  quotes_unlinked: 0,
  tags: 2,
  favorites: 1,
  newsletter_consents: 1,
  history_events: 40,
};

const REVIEW = [{ id: 'n1', title: 'Möte med flera' }];
const SUBJECTS = {
  email: 'asa@angsbacka.test',
  contacts: [{ id: 'p1', name: 'Åsa Öberg', deleted_at: null }],
  users: [],
  unlinked_messages: 0,
};

function bodyOf(init: RequestInit | undefined) {
  return init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : undefined;
}

function page(extra: Record<string, (init?: RequestInit) => Response> = {}) {
  return signedInMember('production', {
    'GET /api/o/exempel/settings/privacy': () => Response.json({ settings: SETTINGS }),
    'GET /api/o/exempel/gdpr/subjects': () => Response.json(SUBJECTS),
    'POST /api/o/exempel/gdpr/erasure-preview': () =>
      Response.json({ counts: COUNTS, notes_to_review: REVIEW }),
    ...extra,
  });
}

async function openDialog() {
  renderApp('/o/exempel/settings/privacy');
  const section = await screen.findByRole('region', { name: 'Begäran om registerutdrag' });
  fireEvent.change(within(section).getByLabelText('E-postadress'), {
    target: { value: 'asa@angsbacka.test' },
  });
  fireEvent.click(within(section).getByRole('button', { name: 'Sök' }));
  fireEvent.click(await within(section).findByRole('button', { name: 'Radera permanent (GDPR)' }));
  return screen.findByRole('alertdialog', { name: 'Radera Åsa Öberg permanent' });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('ErasureDialog', () => {
  it('shows what will be erased and needs the typed word before it erases', async () => {
    const erase = vi.fn<(init?: RequestInit) => Response>(() =>
      Response.json({ erasure_id: 'e1', counts: COUNTS, notes_to_review: REVIEW }),
    );
    const fetch = page({ 'POST /api/o/exempel/gdpr/erasures': erase });
    const dialog = await openDialog();

    expect(within(dialog).getByText('Detta kan inte ångras.')).toBeInTheDocument();
    const messages = await within(dialog).findByRole('row', { name: /E-postmeddelanden/ });
    expect(within(messages).getByText('12')).toBeInTheDocument();
    expect(within(dialog).getByRole('row', { name: /Historikposter/ })).toHaveTextContent('40');
    expect(
      within(dialog).getByText(
        '5 av meddelandena har även andra deltagare. Hela meddelandena raderas.',
      ),
    ).toBeInTheDocument();
    expect(within(dialog).getByText(/1 anteckning är även kopplad till andra poster/)).toBeTruthy();
    expect(within(dialog).getByText(/Radera dem i Outlook/)).toBeInTheDocument();
    const preview = fetch.mock.calls.find(([url]) => String(url).endsWith('/erasure-preview'));
    expect(bodyOf(preview?.[1])).toEqual({ contact_id: 'p1' });

    const confirm = within(dialog).getByRole('button', { name: 'Radera permanent' });
    expect(confirm).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText('Skriv RADERA för att bekräfta'), {
      target: { value: 'radera' },
    });
    expect(confirm).toBeDisabled(); // the exact word, in capitals
    fireEvent.change(within(dialog).getByLabelText('Anledning'), {
      target: { value: 'objection' },
    });
    fireEvent.change(within(dialog).getByLabelText('Anteckning (valfri)'), {
      target: { value: ' Per telefon ' },
    });
    fireEvent.change(within(dialog).getByLabelText('Skriv RADERA för att bekräfta'), {
      target: { value: 'RADERA' },
    });
    expect(erase).not.toHaveBeenCalled();
    fireEvent.click(confirm);

    await waitFor(() => expect(erase).toHaveBeenCalledTimes(1));
    expect(bodyOf(erase.mock.calls[0]?.[0])).toEqual({
      contact_id: 'p1',
      reason: 'objection',
      note: 'Per telefon',
      confirmation: 'RADERA',
    });
    const done = await screen.findByRole('dialog', { name: 'Personen är raderad' });
    expect(within(done).getByText('Anteckningar som kan nämna personen')).toBeInTheDocument();
    expect(within(done).getByText('Möte med flera')).toBeInTheDocument();

    fireEvent.click(within(done).getByRole('button', { name: 'Stäng' }));
    // The erased contact is no longer offered in the search result.
    await waitFor(() => expect(screen.queryByText(/Kontaktperson: Åsa Öberg/)).toBeNull());
  });

  it('says so when the erasure could not be completed and erases nothing twice', async () => {
    page({
      'POST /api/o/exempel/gdpr/erasures': () =>
        Response.json({ error: { code: 'erasure_journal_unavailable' } }, { status: 503 }),
    });
    const dialog = await openDialog();

    fireEvent.change(await within(dialog).findByLabelText('Skriv RADERA för att bekräfta'), {
      target: { value: 'RADERA' },
    });
    await within(dialog).findByRole('row', { name: /Anteckningar/ });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Radera permanent' }));

    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'Raderingen kunde inte slutföras. Försök igen.',
    );
    fireEvent.click(within(dialog).getByRole('button', { name: 'Avbryt' }));
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
    expect(screen.getByText(/Kontaktperson: Åsa Öberg/)).toBeInTheDocument();
  });

  it('is not offered without the erase permission', async () => {
    page({
      'GET /api/o/exempel/context': () =>
        Response.json({
          ...TEST_ORG,
          permissions: TEST_ORG.permissions.filter((p) => p !== 'gdpr.erase'),
        }),
    });
    renderApp('/o/exempel/settings/privacy');
    const section = await screen.findByRole('region', { name: 'Begäran om registerutdrag' });
    fireEvent.change(within(section).getByLabelText('E-postadress'), {
      target: { value: 'asa@angsbacka.test' },
    });
    fireEvent.click(within(section).getByRole('button', { name: 'Sök' }));

    expect(await within(section).findByText(/Kontaktperson: Åsa Öberg/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Radera permanent (GDPR)' })).toBeNull();
  });
});
