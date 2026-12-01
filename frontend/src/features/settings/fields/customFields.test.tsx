import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { type EntityField, isFieldVisible } from '@/api/meta';
import { changeMeta, fieldLabel, formatFieldValue } from '@/components/timeline/formatFieldValue';
import { metaField } from '@/test/metaFields';
import { renderApp, signedInMember } from '@/test/renderApp';

const ALUMN = {
  id: 'f1',
  object_type: 'company',
  key: 'alumn_i_foretaget',
  field_name: 'cf_alumn_i_foretaget',
  label: 'Alumn i företaget',
  help_text: null,
  type: 'boolean',
  is_required: false,
  visible_when: null,
  position: 1,
  is_active: true,
  source_template: null,
  updated_at: '2026-12-01T10:00:00Z',
};

function custom(name: string, type: EntityField['type'], extra: Partial<EntityField> = {}) {
  return {
    ...metaField('company', name, type, { editor: type === 'boolean' ? 'boolean' : 'text' }),
    label: name === 'cf_alumn_i_foretaget' ? 'Alumn i företaget' : 'Plusdetalj',
    custom_key: name.replace('cf_', ''),
    group_key: 'recordPage.customFields',
    ...extra,
  } as EntityField;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('custom field helpers (#47)', () => {
  it('shows a visible_when field only for the matching value', () => {
    const field = custom('cf_detalj', 'text', {
      visible_when: { field_key: 'cf_niva', equals: 'plus' },
    });
    expect(isFieldVisible(field, { cf_niva: 'plus' })).toBe(true);
    expect(isFieldVisible(field, { cf_niva: 'bas' })).toBe(false);
  });

  it('names custom fields in the history by their label and type, also inactive ones', () => {
    const fields = {
      custom_fields: {
        type: 'json' as const,
        label_key: 'fields.common.custom_fields.label',
        options: null,
        custom: { alumn_i_foretaget: { label: 'Alumn i företaget', type: 'boolean' } },
      },
    };
    expect(fieldLabel('custom_fields.alumn_i_foretaget', fields)).toBe('Alumn i företaget');
    const meta = changeMeta('custom_fields.alumn_i_foretaget', fields);
    const ctx = { users: {}, currency: 'SEK', timeZone: 'Europe/Stockholm' };
    expect(formatFieldValue(true, meta, ctx).text).toBe('Ja');
    expect(formatFieldValue(false, meta, ctx).text).toBe('Nej');
  });
});

describe('Anpassade fält settings (#47)', () => {
  it('creates a field and keeps the type fixed when editing', async () => {
    const fetchMock = signedInMember('production', {
      'GET /api/o/exempel/custom-fields': () => Response.json({ fields: [ALUMN], max_active: 30 }),
      'POST /api/o/exempel/custom-fields': () =>
        Response.json(
          { field: { ...ALUMN, id: 'f2', label: 'Nivå', type: 'select' } },
          { status: 201 },
        ),
      'PATCH /api/o/exempel/custom-fields/f1': () =>
        Response.json({ field: { ...ALUMN, is_active: false } }),
      'GET /api/o/exempel/field-options/settings': () => Response.json({ fields: [] }),
    });
    renderApp('/o/exempel/settings/fields?flik=company');

    expect(await screen.findByText('Alumn i företaget')).toBeInTheDocument();
    expect(screen.getByText('1 av 30 aktiva fält')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Nytt fält' }));
    fireEvent.change(screen.getByLabelText('Namn'), { target: { value: 'Nivå' } });
    const typeSelect = screen.getByLabelText('Typ');
    fireEvent.change(typeSelect, { target: { value: 'select' } });
    fireEvent.change(screen.getByLabelText(/Alternativ \(ett per rad\)/), {
      target: { value: 'Bas\nPlus' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Spara' }));
    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(true),
    );
    const post = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST');
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({
      object_type: 'company',
      type: 'select',
      label: 'Nivå',
      help_text: null,
      is_required: false,
      options: ['Bas', 'Plus'],
    });

    const row = (await screen.findByText('Alumn i företaget')).closest('li')!;
    fireEvent.click(within(row).getByRole('button', { name: 'Ändra' }));
    expect(screen.getByLabelText(/^Typ/)).toBeDisabled();
    expect(
      screen.getByText('Typen kan inte ändras. Skapa ett nytt fält om du behöver en annan typ.'),
    ).toBeInTheDocument();
  });
});

describe('custom fields on a record page (#47)', () => {
  it('shows them under Övriga fält, hides by visible_when and edits a boolean', async () => {
    const fetchMock = signedInMember('production', {
      'GET /api/o/exempel/companies/c1': () =>
        Response.json({
          company: {
            id: 'c1',
            name: 'Exempel AB',
            status: 'lead',
            owner: null,
            tags: [],
            cf_alumn_i_foretaget: null,
            cf_niva: 'bas',
            cf_detalj: null,
            created_at: '2026-11-20T10:00:00Z',
            updated_at: '2026-11-30T10:00:00Z',
            deleted_at: null,
          },
        }),
      'GET /api/o/exempel/meta/company': () =>
        Response.json({
          entity_type: 'company',
          singular_key: 'entities.company.singular',
          definite_key: 'entities.company.definite',
          href_template: '/o/{org_slug}/companies/{id}',
          ownable: 'owner_user_id',
          fields: [
            metaField('company', 'name', 'text', {
              editor: 'text',
              group_key: 'companies.groups.basics',
            }),
            custom('cf_alumn_i_foretaget', 'boolean'),
            custom('cf_detalj', 'text', { visible_when: { field_key: 'cf_niva', equals: 'plus' } }),
          ],
        }),
      'GET /api/o/exempel/timeline/company/c1': () =>
        Response.json({ items: [], next_cursor: null, users: {} }),
      'GET /api/o/exempel/records/person': () =>
        Response.json({ rows: [], next_cursor: null, total_count: 0 }),
      'GET /api/o/exempel/records/deal': () =>
        Response.json({ rows: [], next_cursor: null, total_count: 0 }),
      'PATCH /api/o/exempel/companies/c1': () =>
        Response.json({ company: { id: 'c1', name: 'Exempel AB', cf_alumn_i_foretaget: true } }),
    });
    renderApp('/o/exempel/companies/c1');

    const group = (await screen.findByRole('heading', { name: 'Övriga fält' })).closest('section')!;
    expect(within(group).getByText('Alumn i företaget')).toBeInTheDocument();
    expect(within(group).queryByText('Plusdetalj')).not.toBeInTheDocument();

    fireEvent.click(within(group).getByRole('button', { name: /Alumn i företaget/ }));
    fireEvent.change(await screen.findByRole('combobox', { name: 'Alumn i företaget' }), {
      target: { value: 'true' },
    });
    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'PATCH')).toBe(true),
    );
    const patch = fetchMock.mock.calls.find(([, init]) => init?.method === 'PATCH');
    expect(JSON.parse(String(patch?.[1]?.body))).toEqual({
      changes: [{ field: 'cf_alumn_i_foretaget', expected: null, value: true }],
    });
  });
});
