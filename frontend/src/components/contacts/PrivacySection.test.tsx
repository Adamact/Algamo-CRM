import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { metaField } from '@/test/metaFields';
import { renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

const PERSON_META = {
  entity_type: 'person',
  singular_key: 'entities.person.singular',
  definite_key: 'entities.person.definite',
  href_template: '/o/{org_slug}/people/{id}',
  ownable: 'owner_user_id',
  fields: [
    metaField('person', 'first_name', 'text', {
      editor: 'text',
      group_key: 'people.groups.basics',
    }),
  ],
};

function person(extra: Record<string, unknown> = {}) {
  return {
    id: 'p1',
    display_name: 'Åsa Öberg',
    first_name: 'Åsa',
    last_name: 'Öberg',
    company: null,
    company_id: null,
    owner: null,
    owner_user_id: null,
    emails: [],
    tags: [],
    legal_basis: 'legitimate_interest',
    legal_basis_note: null,
    data_source: 'manual',
    data_source_detail: null,
    collected_at: '2026-11-01T10:00:00Z',
    privacy_info_provided_at: null,
    do_not_contact: false,
    objected_at: null,
    objection_note: null,
    created_at: '2026-11-01T10:00:00Z',
    updated_at: '2026-11-30T10:00:00Z',
    deleted_at: null,
    ...extra,
  };
}

function page(
  row: Record<string, unknown>,
  extra: Record<string, (init?: RequestInit) => Response> = {},
) {
  return signedInMember('production', {
    'GET /api/o/exempel/people/p1': () => Response.json({ person: row }),
    'GET /api/o/exempel/meta/person': () => Response.json(PERSON_META),
    'GET /api/o/exempel/timeline/person/p1': () =>
      Response.json({ items: [], next_cursor: null, users: {} }),
    'GET /api/o/exempel/records/deal': () =>
      Response.json({ rows: [], next_cursor: null, total_count: 0 }),
    ...extra,
  });
}

function bodyOf(init: RequestInit | undefined) {
  return JSON.parse(String(init?.body)) as Record<string, unknown>;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('PrivacySection', () => {
  it('lets a member set "Kontakta inte" and change the legal basis', async () => {
    const save = vi.fn(() => Response.json({ person: person({ do_not_contact: true }) }));
    page(person(), { 'PUT /api/o/exempel/people/p1/privacy': save });
    renderApp('/o/exempel/people/p1');

    const section = await screen.findByRole('region', { name: 'Integritet' });
    fireEvent.click(within(section).getByRole('checkbox', { name: 'Kontakta inte' }));
    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
    expect(bodyOf((save.mock.calls[0] as unknown as [RequestInit])[0])).toEqual({
      do_not_contact: true,
    });

    fireEvent.change(within(section).getByLabelText('Rättslig grund'), {
      target: { value: 'consent' },
    });
    await waitFor(() => expect(save).toHaveBeenCalledTimes(2));
    expect(bodyOf((save.mock.calls[1] as unknown as [RequestInit])[0])).toEqual({
      legal_basis: 'consent',
    });
  });

  it('"Markera som informerad" sets the date', async () => {
    const save = vi.fn(() =>
      Response.json({ person: person({ privacy_info_provided_at: '2026-12-08T10:00:00Z' }) }),
    );
    page(person(), { 'PUT /api/o/exempel/people/p1/privacy': save });
    renderApp('/o/exempel/people/p1');

    const section = await screen.findByRole('region', { name: 'Integritet' });
    fireEvent.click(within(section).getByRole('button', { name: 'Markera som informerad' }));
    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
    const body = bodyOf((save.mock.calls[0] as unknown as [RequestInit])[0]);
    expect(Object.keys(body)).toEqual(['privacy_info_provided_at']);
    expect(typeof body.privacy_info_provided_at).toBe('string');
  });

  it('shows a member that only an admin clears the block', async () => {
    page(person({ do_not_contact: true, objected_at: '2026-11-20T09:00:00Z' }), {
      'GET /api/o/exempel/context': () =>
        Response.json({
          ...TEST_ORG,
          membership: { role: 'member', title: null },
          permissions: TEST_ORG.permissions.filter((p) => p !== 'org.settings.update'),
        }),
    });
    renderApp('/o/exempel/people/p1');

    const section = await screen.findByRole('region', { name: 'Integritet' });
    expect(within(section).getByRole('checkbox', { name: 'Kontakta inte' })).toBeDisabled();
    expect(within(section).getByText(/Bara en administratör kan ta bort spärren/)).toBeTruthy();
  });

  it('asks an admin why before clearing the block', async () => {
    const save = vi.fn(() => Response.json({ person: person() }));
    page(person({ do_not_contact: true, objected_at: '2026-11-20T09:00:00Z' }), {
      'PUT /api/o/exempel/people/p1/privacy': save,
    });
    renderApp('/o/exempel/people/p1');

    const section = await screen.findByRole('region', { name: 'Integritet' });
    fireEvent.click(within(section).getByRole('checkbox', { name: 'Kontakta inte' }));
    const clear = within(section).getByRole('button', { name: 'Ta bort spärren' });
    expect(clear).toBeDisabled();
    fireEvent.change(within(section).getByLabelText('Ange varför spärren tas bort.'), {
      target: { value: 'Bad om kontakt igen.' },
    });
    fireEvent.click(clear);

    await waitFor(() => expect(save).toHaveBeenCalled());
    expect(bodyOf((save.mock.calls[0] as unknown as [RequestInit])[0])).toEqual({
      do_not_contact: false,
      objection_note: 'Bad om kontakt igen.',
    });
  });
});
