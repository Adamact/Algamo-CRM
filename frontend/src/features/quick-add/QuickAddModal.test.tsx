import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { renderApp, signedInMember } from '@/test/renderApp';

const PARSED = {
  contact: {
    first_name: 'Anna',
    last_name: 'Berg',
    job_title: 'Inköpschef',
    email: 'anna.berg@exempelgrossisten.test',
    mobile_phone: '+46701740605',
  },
  company: { name: 'Exempel Grossisten AB', domain: 'exempelgrossisten.test' },
  check: ['contact.job_title'],
  existing_person: null,
  company_match: { id: 'c1', name: 'Exempel Grossisten AB' },
};

function bodyOf(init: RequestInit | undefined) {
  return JSON.parse(String(init?.body)) as Record<string, unknown>;
}

function handlers(extra: Record<string, (init?: RequestInit) => Response> = {}) {
  return {
    'GET /api/o/exempel/records/person': () =>
      Response.json({ rows: [], next_cursor: null, total_count: 0 }),
    ...extra,
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('QuickAddModal', () => {
  it('reads a pasted signature and saves the contact linked to the existing company', async () => {
    const parse = vi.fn(() => Response.json(PARSED));
    const save = vi.fn(() =>
      Response.json({ person: { id: 'p9', display_name: 'Anna Berg' } }, { status: 201 }),
    );
    signedInMember(
      'production',
      handlers({
        'POST /api/o/exempel/quick-add/parse': parse,
        'POST /api/o/exempel/quick-add/save': save,
      }),
    );
    renderApp('/o/exempel/people');

    fireEvent.click(await screen.findByRole('button', { name: 'Snabbregistrera' }));
    const dialog = screen.getByRole('dialog', { name: 'Snabbregistrera kontakt' });
    fireEvent.change(within(dialog).getByLabelText('Klistra in e-postsignaturen'), {
      target: { value: 'Mvh\nAnna Berg' },
    });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Läs in' }));

    expect(await within(dialog).findByDisplayValue('Inköpschef')).toBeInTheDocument();
    expect(within(dialog).getByText('Kontrollera')).toBeInTheDocument();
    expect(
      within(dialog).getByRole('radio', {
        name: 'Kopplas till befintlig kund: Exempel Grossisten AB',
      }),
    ).toBeChecked();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Spara' }));

    await waitFor(() => expect(save).toHaveBeenCalled());
    const body = bodyOf((save.mock.calls[0] as unknown as [RequestInit])[0]);
    expect(body).toMatchObject({
      contact: PARSED.contact,
      company_mode: 'existing',
      company_id: 'c1',
      save_note: false,
    });
    // The signature itself is not sent to be stored unless the note box is ticked.
    expect(body.text).toBeUndefined();
  });

  it('suggests a name from a LinkedIn link without fetching it', async () => {
    const parse = vi.fn((init?: RequestInit) => {
      void init;
      return Response.json({
        contact: { linkedin_url: 'https://www.linkedin.com/in/anna-%C3%B6berg-1a2b3c' },
        company: {},
        check: [],
        existing_person: { id: 'p1', name: 'Anna Öberg', reason: 'linkedin_url' },
        company_match: null,
      });
    });
    const fetchMock = signedInMember(
      'production',
      handlers({ 'POST /api/o/exempel/quick-add/parse': parse }),
    );
    renderApp('/o/exempel/people');

    fireEvent.click(await screen.findByRole('button', { name: 'Snabbregistrera' }));
    const dialog = screen.getByRole('dialog', { name: 'Snabbregistrera kontakt' });
    fireEvent.click(within(dialog).getByRole('tab', { name: 'LinkedIn-länk' }));
    fireEvent.change(within(dialog).getByLabelText('Klistra in länken till LinkedIn-profilen'), {
      target: { value: 'se.linkedin.com/in/anna-%C3%B6berg-1a2b3c?trk=x' },
    });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Läs in' }));

    expect(await within(dialog).findByDisplayValue('Öberg')).toBeInTheDocument();
    expect(within(dialog).getByText('Finns redan: Anna Öberg')).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: 'Spara' })).toBeDisabled();
    expect(bodyOf(parse.mock.calls[0]?.[0])).toEqual({
      text: 'https://www.linkedin.com/in/anna-%C3%B6berg-1a2b3c',
    });
    // Every request went to the CRM's own API.
    const urls = fetchMock.mock.calls.map(([url]) => String(url));
    expect(urls.every((url) => url.startsWith('/api/'))).toBe(true);
  });
});
