import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

const SETTINGS = {
  default_legal_basis: 'legitimate_interest',
  lia_text: 'Vår avvägning.',
  lia_updated_at: null,
  lia_updated_by: null,
  privacy_notice_url: null,
  stale_after_months: 18,
};

const CONTACTS = [
  {
    id: 'p1',
    name: 'Åsa Öberg',
    company_id: 'c1',
    company_name: 'Ängsbacka AB',
    last_activity_at: '2024-03-01T09:00:00+00:00',
    flagged_at: '2026-12-01T02:30:00+00:00',
    data_source: 'import',
    legal_basis: 'legitimate_interest',
  },
  {
    id: 'p2',
    name: null,
    company_id: null,
    company_name: null,
    last_activity_at: '2024-05-15T09:00:00+00:00',
    flagged_at: '2026-12-01T02:30:00+00:00',
    data_source: 'manual',
    legal_basis: 'consent',
  },
];

const REVIEW = 'GET /api/o/exempel/privacy/retention';
const PRIVACY = 'GET /api/o/exempel/settings/privacy';

function bodyOf(init: RequestInit | undefined) {
  return init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : undefined;
}

function page(
  contacts: typeof CONTACTS,
  extra: Record<string, (init?: RequestInit) => Response> = {},
) {
  return signedInMember('production', {
    [PRIVACY]: () => Response.json({ settings: SETTINGS }),
    [REVIEW]: () => Response.json({ contacts, count: contacts.length, bulk_limit: 100 }),
    'GET /api/o/exempel/privacy/retention/count': () => Response.json({ count: contacts.length }),
    ...extra,
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('RetentionReviewPage', () => {
  it('lists the flagged contacts with their source and legal basis', async () => {
    page(CONTACTS);
    renderApp('/o/exempel/settings/privacy/retention');

    expect(await screen.findByRole('heading', { name: 'Gallring' })).toBeInTheDocument();
    expect(
      await screen.findByText(/Kontaktpersoner utan aktivitet på 18 månader flaggas varje natt/),
    ).toBeInTheDocument();
    const row = (await screen.findByRole('link', { name: 'Åsa Öberg' })).closest('tr')!;
    expect(within(row).getByText('Ängsbacka AB')).toBeInTheDocument();
    expect(within(row).getByText('1 mars 2024')).toBeInTheDocument();
    expect(within(row).getByText('Import')).toBeInTheDocument();
    expect(within(row).getByText('Berättigat intresse')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Namnlös kontakt' })).toHaveAttribute(
      'href',
      '/o/exempel/people/p2',
    );
    // Nothing chosen yet: the bulk actions wait.
    expect(screen.getByRole('button', { name: 'Behåll' })).toBeDisabled();
  });

  it('keeps the chosen contacts with a date and a required reason', async () => {
    const keep = vi.fn<(init?: RequestInit) => Response>(() =>
      Response.json({ kept: 2, count: 0 }),
    );
    page(CONTACTS, { 'POST /api/o/exempel/privacy/retention/keep': keep });
    renderApp('/o/exempel/settings/privacy/retention');

    fireEvent.click(await screen.findByRole('checkbox', { name: 'Välj alla' }));
    expect(screen.getByText('2 valda')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Behåll' }));
    const dialog = await screen.findByRole('dialog', { name: 'Behåll 2 kontakter' });
    const submit = within(dialog).getByRole('button', { name: 'Behåll' });
    expect(submit).toBeDisabled(); // no reason yet
    fireEvent.change(within(dialog).getByLabelText('Behåll till'), {
      target: { value: '2027-12-01' },
    });
    fireEvent.change(within(dialog).getByLabelText('Skäl'), {
      target: { value: ' Aktuell nästa säsong ' },
    });
    fireEvent.click(submit);

    await waitFor(() => expect(keep).toHaveBeenCalledTimes(1));
    expect(bodyOf(keep.mock.calls[0]?.[0])).toEqual({
      contact_ids: ['p1', 'p2'],
      keep_until: '2027-12-01',
      reason: 'Aktuell nästa säsong',
    });
    expect(await screen.findByText('2 kontakter behålls.')).toBeInTheDocument();
  });

  it('erases several contacts after one typed confirmation and lists notes to review', async () => {
    const erase = vi.fn<(init?: RequestInit) => Response>(() =>
      Response.json({
        erased: 1,
        notes_to_review: [{ id: 'n1', title: 'Möte med flera' }],
        count: 1,
      }),
    );
    page(CONTACTS, { 'POST /api/o/exempel/privacy/retention/erase': erase });
    renderApp('/o/exempel/settings/privacy/retention');

    fireEvent.click(await screen.findByRole('checkbox', { name: 'Välj Åsa Öberg' }));
    expect(screen.getByText('1 vald')).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole('button', { name: 'Radera permanent (GDPR)' })[0]!);
    const dialog = await screen.findByRole('alertdialog', {
      name: 'Radera 1 kontakt permanent',
    });
    expect(within(dialog).getByText('Detta kan inte ångras.')).toBeInTheDocument();
    const confirm = within(dialog).getByRole('button', { name: 'Radera permanent' });
    expect(confirm).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText('Skriv RADERA för att bekräfta'), {
      target: { value: 'RADERA' },
    });
    fireEvent.click(confirm);

    await waitFor(() => expect(erase).toHaveBeenCalledTimes(1));
    expect(bodyOf(erase.mock.calls[0]?.[0])).toEqual({
      contact_ids: ['p1'],
      confirmation: 'RADERA',
    });
    expect(await screen.findByText('1 kontakt har raderats permanent.')).toBeInTheDocument();
    expect(screen.getByText('Anteckningar som kan nämna personen')).toBeInTheDocument();
    expect(screen.getByText('Möte med flera')).toBeInTheDocument();
  });

  it('opens the erasure dialog for one contact with the reason Gallring', async () => {
    page(CONTACTS, {
      'POST /api/o/exempel/gdpr/erasure-preview': () =>
        Response.json({ error: { code: 'not_found' } }, { status: 404 }),
    });
    renderApp('/o/exempel/settings/privacy/retention');

    fireEvent.click(await screen.findByRole('button', { name: 'Radera Åsa Öberg permanent' }));

    const dialog = await screen.findByRole('alertdialog', { name: 'Radera Åsa Öberg permanent' });
    expect(within(dialog).getByLabelText('Anledning')).toHaveValue('retention');
  });

  it('shows the empty state', async () => {
    page([]);
    renderApp('/o/exempel/settings/privacy/retention');

    expect(await screen.findByText('Inga kontakter behöver granskas just nu.')).toBeInTheDocument();
  });

  it('is not there for a member, and the badge counts for an admin', async () => {
    const fetch = page(CONTACTS, {
      'GET /api/o/exempel/context': () =>
        Response.json({
          ...TEST_ORG,
          membership: { role: 'member', title: null },
          permissions: TEST_ORG.permissions.filter((p) => p !== 'gdpr.erase'),
        }),
    });
    renderApp('/o/exempel/settings/privacy/retention');
    expect(await screen.findByText(/Sidan finns inte|hittades inte/)).toBeInTheDocument();
    expect(fetch.mock.calls.some(([url]) => String(url).includes('/privacy/retention'))).toBe(
      false,
    );
  });

  it('shows the badge on Inställningar → Integritet', async () => {
    page(CONTACTS);
    renderApp('/o/exempel/settings/privacy');

    expect(await screen.findByText('2 kontakter att granska för gallring')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Öppna Gallring' })).toHaveAttribute(
      'href',
      '/o/exempel/settings/privacy/retention',
    );
  });
});
