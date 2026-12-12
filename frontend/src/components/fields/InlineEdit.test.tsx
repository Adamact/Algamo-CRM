import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { metaField } from '@/test/metaFields';
import { renderApp, signedInMember } from '@/test/renderApp';

const STATUS = metaField('company', 'status', 'select', {
  editor: 'select',
  options: [
    { value: 'lead', label: 'Lead', is_default: true, is_active: true },
    { value: 'customer', label: 'Kund', is_default: false, is_active: true },
  ],
});

const META = {
  entity_type: 'company',
  singular_key: 'entities.company.singular',
  definite_key: 'entities.company.definite',
  href_template: '/o/{org_slug}/companies/{id}',
  ownable: 'owner_user_id',
  fields: [
    metaField('company', 'name', 'text', { editor: 'text' }),
    STATUS,
    metaField('company', 'city', 'text', { editor: 'text' }),
    metaField('company', 'domain', 'text', { editor: 'text' }),
    metaField('company', 'created_at', 'date', { editable: false }),
  ],
};

const ROW = {
  id: 'c1',
  name: 'Örebro Bygg AB',
  status: 'lead',
  city: 'Örebro',
  domain: null,
  created_at: '2026-11-30T10:00:00Z',
  tags: [],
};

function bodyOf(init: RequestInit | undefined) {
  return init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : undefined;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

function mock(patch: (init: RequestInit | undefined) => Response | Promise<Response>) {
  return signedInMember('production', {
    'GET /api/o/exempel/meta/company': () => Response.json(META),
    'GET /api/o/exempel/records/company': () =>
      Response.json({ rows: [ROW], next_cursor: null, total_count: 1 }),
    'PATCH /api/o/exempel/companies/c1': patch,
  });
}

async function cell(text: string): Promise<HTMLElement> {
  return (await screen.findByText(text)).closest('td') as HTMLElement;
}

describe('inline editing in the record table', () => {
  it('saves a select with the value the cell showed as expected', async () => {
    let row = ROW;
    const fetchMock = signedInMember('production', {
      'GET /api/o/exempel/meta/company': () => Response.json(META),
      'GET /api/o/exempel/records/company': () =>
        Response.json({ rows: [row], next_cursor: null, total_count: 1 }),
      'PATCH /api/o/exempel/companies/c1': () => {
        row = { ...ROW, status: 'customer' };
        return Response.json({ company: row });
      },
    });
    renderApp('/o/exempel/companies?c=name,status,city');

    fireEvent.click(await cell('Lead'));
    fireEvent.change(screen.getByRole('combobox', { name: 'Status' }), {
      target: { value: 'customer' },
    });

    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'PATCH')).toBe(true),
    );
    const call = fetchMock.mock.calls.find(([, init]) => init?.method === 'PATCH');
    expect(bodyOf(call?.[1])).toEqual({
      changes: [{ field: 'status', expected: 'lead', value: 'customer' }],
    });
    expect(await cell('Kund')).toBeInTheDocument();
  });

  it('keeps the editor open with the message for a validation error', async () => {
    mock(() =>
      Response.json(
        { error: { code: 'invalid_field', field: 'domain', reason: 'invalid' } },
        { status: 422 },
      ),
    );
    renderApp('/o/exempel/companies?c=name,domain');
    await screen.findByText('Örebro Bygg AB');
    const row = screen.getByText('Örebro Bygg AB').closest('tr') as HTMLElement;
    // Cell 0 is the bulk selection checkbox (#44), 1 the name, 2 Domän.
    fireEvent.click(within(row).getAllByRole('cell')[2] as HTMLElement);

    const input = screen.getByRole('textbox', { name: 'Domän' });
    fireEvent.change(input, { target: { value: 'inte en domän' } });
    fireEvent.keyDown(input, { key: 'Enter' });

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Ange en domän, till exempel foretaget.se.',
    );
    expect(screen.getByRole('textbox', { name: 'Domän' })).toBeInTheDocument();
  });

  it('shows the conflict toast and the newer value on 409', async () => {
    let fresh = false;
    signedInMember('production', {
      'GET /api/o/exempel/meta/company': () => Response.json(META),
      'GET /api/o/exempel/records/company': () =>
        Response.json({
          rows: [fresh ? { ...ROW, city: 'Umeå' } : ROW],
          next_cursor: null,
          total_count: 1,
        }),
      'PATCH /api/o/exempel/companies/c1': () => {
        fresh = true;
        return Response.json(
          {
            error: {
              code: 'record_conflict',
              field: 'city',
              current_value: 'Umeå',
              changed_by: 'Erik Lund',
            },
          },
          { status: 409 },
        );
      },
    });
    renderApp('/o/exempel/companies?c=name,city');

    fireEvent.click(await cell('Örebro'));
    const input = screen.getByRole('textbox', { name: 'Ort' });
    fireEvent.change(input, { target: { value: 'Luleå' } });
    fireEvent.keyDown(input, { key: 'Enter' });

    expect(
      await screen.findByText('Ort har ändrats av Erik Lund. Värdet har uppdaterats.'),
    ).toBeInTheDocument();
    expect(await cell('Umeå')).toBeInTheDocument();
  });

  it('rolls the value back when the network fails', async () => {
    mock(() => {
      throw new TypeError('Failed to fetch');
    });
    renderApp('/o/exempel/companies?c=name,city');

    fireEvent.click(await cell('Örebro'));
    const input = screen.getByRole('textbox', { name: 'Ort' });
    fireEvent.change(input, { target: { value: 'Luleå' } });
    fireEvent.keyDown(input, { key: 'Enter' });

    expect(await screen.findByText(/Kunde inte spara/)).toBeInTheDocument();
    expect(await cell('Örebro')).toBeInTheDocument();
    expect(screen.queryByText('Luleå')).not.toBeInTheDocument();
  });

  it('moves with arrows, edits with Enter, saves with Enter and moves on with Tab', async () => {
    const fetchMock = mock((init) => {
      const { changes } = bodyOf(init) as { changes: { field: string; value: string }[] };
      const change = changes[0];
      return Response.json({ company: { ...ROW, [change?.field ?? 'x']: change?.value } });
    });
    renderApp('/o/exempel/companies?c=name,city,domain');
    const name = await cell('Örebro Bygg AB');
    name.focus();

    fireEvent.keyDown(name, { key: 'ArrowRight' });
    await waitFor(() => expect(document.activeElement?.textContent).toBe('Örebro'));
    fireEvent.keyDown(document.activeElement as HTMLElement, { key: 'Enter' });
    const city = screen.getByRole('textbox', { name: 'Ort' });
    fireEvent.change(city, { target: { value: 'Umeå' } });
    fireEvent.keyDown(city, { key: 'Tab' });

    const domain = await screen.findByRole('textbox', { name: 'Domän' });
    fireEvent.change(domain, { target: { value: 'orebro.test' } });
    fireEvent.keyDown(domain, { key: 'Enter' });

    await waitFor(() =>
      expect(fetchMock.mock.calls.filter(([, init]) => init?.method === 'PATCH')).toHaveLength(2),
    );
    const fields = fetchMock.mock.calls
      .filter(([, init]) => init?.method === 'PATCH')
      .map(([, init]) => (bodyOf(init) as { changes: { field: string }[] }).changes[0]?.field);
    expect(fields).toEqual(['city', 'domain']);
  });
});
