import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { renderApp, signedInMember } from '@/test/renderApp';

const PAIRS = '/api/o/exempel/duplicate-pairs';
const COUNTS = '/api/o/exempel/duplicate-pairs/counts';
const PREVIEW = '/api/o/exempel/merge/preview/company/c1/c2';

function card(id: string, name: string) {
  return {
    id,
    name,
    org_number: null,
    domain: 'grossist.example',
    city: null,
    owner_name: null,
    created_at: '2026-11-02T10:00:00+00:00',
    deleted: false,
  };
}

const PAIR = {
  a: card('c1', 'Exempel Grossisten AB'),
  b: card('c2', 'Exempel Grossisten i Malmö AB'),
  reasons: [{ kind: 'domain' }],
  strength: 'strong',
};

function preview() {
  return Response.json({
    entity_type: 'company',
    default_survivor_id: 'c1',
    differing_fields: ['city'],
    impact: {
      c1: { 'people.company_id': 3 },
      c2: { 'people.company_id': 2, 'notes.record_id': 1 },
    },
    updated_at: { c1: '2026-12-01T10:00:00+00:00', c2: '2026-12-02T10:00:00+00:00' },
  });
}

function routes(extra: Record<string, (init?: RequestInit) => Response> = {}) {
  return {
    [`GET ${COUNTS}`]: () => Response.json({ counts: { company: 1, person: 0 } }),
    [`GET ${PAIRS}`]: () => Response.json({ pairs: [PAIR], total: 1, next_cursor: null }),
    [`GET ${PREVIEW}`]: preview,
    'GET /api/o/exempel/companies/c1': () =>
      Response.json({ company: { id: 'c1', name: 'Exempel Grossisten AB', city: 'Lund' } }),
    'GET /api/o/exempel/companies/c2': () =>
      Response.json({
        company: { id: 'c2', name: 'Exempel Grossisten i Malmö AB', city: 'Malmö' },
      }),
    ...extra,
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('MergeDialog', () => {
  it('shows names and formatted values, never a user id or a bare number', async () => {
    signedInMember(
      'production',
      routes({
        [`GET ${PREVIEW}`]: () =>
          Response.json({
            entity_type: 'company',
            default_survivor_id: 'c1',
            differing_fields: ['owner_user_id', 'org_number', 'phone'],
            impact: { c1: {}, c2: {} },
            updated_at: { c1: '2026-12-01T10:00:00+00:00', c2: '2026-12-02T10:00:00+00:00' },
          }),
        'GET /api/o/exempel/companies/c1': () =>
          Response.json({
            company: {
              id: 'c1',
              name: 'Exempel Grossisten AB',
              owner_user_id: '0a19722b-c075-5e0a-b731-7e6a4e71405c',
              owner: { id: '0a19722b-c075-5e0a-b731-7e6a4e71405c', name: 'Åsa Öhman' },
              org_number: '5566778899',
              org_number_formatted: '556677-8899',
              phone: '+46701740647',
              phone_display: '070-174 06 47',
            },
          }),
        'GET /api/o/exempel/companies/c2': () =>
          Response.json({
            company: {
              id: 'c2',
              name: 'Exempel Grossisten i Malmö AB',
              owner_user_id: '24c68deb-10df-5ea1-a7ba-a812528dc3aa',
              owner: null,
              org_number: null,
              phone: null,
            },
          }),
      }),
    );
    renderApp('/o/exempel/dubbletter');
    fireEvent.click(await screen.findByRole('button', { name: 'Slå ihop' }));

    const dialog = await screen.findByRole('dialog');
    expect(await within(dialog).findByText('Åsa Öhman')).toBeInTheDocument();
    expect(within(dialog).getByText('556677-8899')).toBeInTheDocument();
    expect(within(dialog).getByText('070-174 06 47')).toBeInTheDocument();
    // An owner who is no longer a member: named as unknown, not shown as an id.
    expect(within(dialog).getByText('Okänd användare')).toBeInTheDocument();
    expect(dialog.textContent).not.toMatch(/0a19722b|24c68deb|5566778899|\+46701740647/);
  });

  it('shows differing fields and what moves, and sends the choices', async () => {
    const merge = vi.fn<(init?: RequestInit) => Response>(() =>
      Response.json({ operation_id: 'op1', survivor_id: 'c1', merged_id: 'c2', moved: 3 }),
    );
    signedInMember('production', routes({ 'POST /api/o/exempel/merge': merge }));

    renderApp('/o/exempel/dubbletter');
    fireEvent.click(await screen.findByRole('button', { name: 'Slå ihop' }));

    const dialog = await screen.findByRole('dialog');
    expect(await within(dialog).findByText('Lund')).toBeInTheDocument();
    expect(
      within(dialog).getByText(
        '3 kopplade rader flyttas från Exempel Grossisten i Malmö AB till Exempel Grossisten AB.',
      ),
    ).toBeInTheDocument();
    fireEvent.click(within(dialog).getByLabelText(/Behåll .* från Exempel Grossisten i Malmö AB/));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Slå ihop' }));

    await waitFor(() => expect(merge).toHaveBeenCalled());
    const body = JSON.parse(String(merge.mock.calls[0]?.[0]?.body)) as Record<string, unknown>;
    expect(body).toMatchObject({
      entity_type: 'company',
      survivor_id: 'c1',
      merged_id: 'c2',
      field_choices: { city: 'merged' },
      expected_updated_at: { c1: '2026-12-01T10:00:00+00:00', c2: '2026-12-02T10:00:00+00:00' },
    });
    expect(body).not.toHaveProperty('confirm_different_org_numbers');
    expect(await screen.findByText('Posterna har slagits ihop')).toBeInTheDocument();
  });

  it('asks again when someone changed a record meanwhile', async () => {
    signedInMember(
      'production',
      routes({
        'POST /api/o/exempel/merge': () =>
          Response.json({ error: { code: 'stale_write' } }, { status: 409 }),
      }),
    );

    renderApp('/o/exempel/dubbletter');
    fireEvent.click(await screen.findByRole('button', { name: 'Slå ihop' }));
    const dialog = await screen.findByRole('dialog');
    await within(dialog).findByText('Lund');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Slå ihop' }));

    expect(
      await within(dialog).findByText(
        'Någon har ändrat posterna under tiden. Värdena är uppdaterade; välj igen.',
      ),
    ).toBeInTheDocument();
  });

  it('requires a confirmation when the organisationsnummer differ', async () => {
    signedInMember(
      'production',
      routes({
        'GET /api/o/exempel/companies/c1': () =>
          Response.json({
            company: { id: 'c1', name: 'Exempel Grossisten AB', org_number: '556677-8899' },
          }),
        'GET /api/o/exempel/companies/c2': () =>
          Response.json({
            company: { id: 'c2', name: 'Exempel Grossisten i Malmö AB', org_number: '556000-0001' },
          }),
      }),
    );

    renderApp('/o/exempel/dubbletter');
    fireEvent.click(await screen.findByRole('button', { name: 'Slå ihop' }));
    const dialog = await screen.findByRole('dialog');
    const confirm = await within(dialog).findByRole('checkbox');
    const submit = within(dialog).getByRole('button', { name: 'Slå ihop' });
    expect(submit).toBeDisabled();
    fireEvent.click(confirm);
    expect(submit).toBeEnabled();
  });
});
