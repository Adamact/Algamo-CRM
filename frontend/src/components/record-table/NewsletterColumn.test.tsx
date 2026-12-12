import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { metaField } from '@/test/metaFields';
import { renderApp, signedInMember } from '@/test/renderApp';

const OPTIONS = ['subscribed', 'existing_customer', 'pending', 'suppressed', 'none'].map(
  (value) => ({
    value,
    label_key: `fields.person.newsletter_status.${value}`,
    is_active: true,
  }),
);

const META = {
  entity_type: 'person',
  singular_key: 'entities.person.singular',
  definite_key: 'entities.person.definite',
  href_template: '/o/{org_slug}/people/{id}',
  ownable: 'owner_user_id',
  fields: [
    metaField('person', 'full_name', 'text', { computed: true }),
    metaField('person', 'newsletter_status', 'select', {
      computed: true,
      sortable: false,
      editable: false,
      options: OPTIONS,
    }),
  ],
};

function person(id: string, name: string, state: string, status: string, since: string | null) {
  return {
    id,
    display_name: name,
    first_name: name,
    last_name: '',
    emails: [],
    tags: [],
    do_not_contact: false,
    newsletter_status: status,
    newsletter: { state, status, since },
  };
}

const ROWS = [
  person('p1', 'Åsa Öberg', 'subscribed', 'subscribed', '2026-11-02'),
  person('p2', 'Per Holm', 'bounced', 'suppressed', '2026-12-01'),
];

function urlsOf(fetchMock: ReturnType<typeof signedInMember>): URL[] {
  return fetchMock.mock.calls
    .map(([url]) => String(url))
    .filter((url) => url.startsWith('/api/o/exempel/records/person'))
    .map((url) => new URL(url, 'http://localhost'));
}

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('Nyhetsbrev in the people table (#139)', () => {
  it('shows the compact chip and the "Spärrad för utskick" badge, and filters', async () => {
    const list = () => Response.json({ rows: ROWS, next_cursor: null, total_count: 2 });
    const fetchMock = signedInMember('production', {
      'GET /api/o/exempel/meta/person': () => Response.json(META),
      'GET /api/o/exempel/records/person': list,
    });
    // Not a default column: added from "Kolumner" (here: a shared URL).
    renderApp('/o/exempel/people?c=full_name,newsletter_status');

    const asa = (await screen.findByText('Åsa Öberg')).closest('tr') as HTMLElement;
    const per = screen.getByText('Per Holm').closest('tr') as HTMLElement;
    // Compact: no date in the narrow column.
    expect(within(asa).getByText('Prenumererar')).toBeInTheDocument();
    expect(within(asa).queryByText('Spärrad för utskick')).not.toBeInTheDocument();
    expect(within(per).getByText('Spärrad – studsade')).toBeInTheDocument();
    expect(within(per).getByText('Spärrad för utskick')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Filter' }));
    const picker = screen.getByRole('dialog', { name: 'Lägg till filter' });
    fireEvent.change(within(picker).getByLabelText('Fält'), {
      target: { value: 'newsletter_status' },
    });
    expect(
      within(picker)
        .getAllByRole('checkbox')
        .map((c) => c.parentElement?.textContent?.trim()),
    ).toEqual(['Prenumererar', 'Befintlig kund', 'Väntar', 'Avregistrerad/Spärrad', 'Ingen']);
    fireEvent.click(within(picker).getByLabelText('Avregistrerad/Spärrad'));
    fireEvent.click(within(picker).getByRole('button', { name: 'Lägg till' }));

    await waitFor(() =>
      expect(
        urlsOf(fetchMock).some(
          (u) =>
            u.searchParams.get('filters') ===
            JSON.stringify([{ field: 'newsletter_status', op: 'any_of', value: ['suppressed'] }]),
        ),
      ).toBe(true),
    );
  });
});
