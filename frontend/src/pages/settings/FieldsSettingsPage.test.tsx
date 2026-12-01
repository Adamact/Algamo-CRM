import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { expectNoA11yViolations } from '@/test/a11y';
import { renderApp, signedInMember } from '@/test/renderApp';

function option(id: string, label: string, extra: Record<string, unknown> = {}) {
  return {
    id,
    value: id,
    label,
    color: null,
    position: 0,
    is_default: false,
    is_system: false,
    is_active: true,
    usage: 0,
    updated_at: '2026-12-01T10:00:00Z',
    ...extra,
  };
}

const COMPANY_FIELDS = {
  fields: [
    {
      field_key: 'status',
      label_key: 'fields.company.status.label',
      options: [
        option('lead', 'Lead', { is_default: true }),
        option('prospect', 'Prospekt', { usage: 12 }),
      ],
    },
  ],
};

const PERSON_FIELDS = {
  fields: [
    {
      field_key: 'outreach_status',
      label_key: 'fields.person.outreach_status.label',
      options: [option('not_contacted', 'Ej kontaktad', { is_system: true, is_default: true })],
    },
  ],
};

const TAGS = {
  tags: [
    { id: 't1', name: 'grossister', color: null, usage: 30 },
    { id: 't2', name: 'Grossist', color: 'blue', usage: 10 },
  ],
};

function handlers(extra: Record<string, (init?: RequestInit) => Response> = {}) {
  return {
    'GET /api/o/exempel/field-options/settings?object_type=company': () =>
      Response.json(COMPANY_FIELDS),
    'GET /api/o/exempel/field-options/settings?object_type=person': () =>
      Response.json(PERSON_FIELDS),
    'GET /api/o/exempel/field-options/settings?object_type=deal': () =>
      Response.json({ fields: [] }),
    'GET /api/o/exempel/tags?usage=true': () => Response.json(TAGS),
    ...extra,
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('FieldsSettingsPage', () => {
  it('lists the options of each select field with usage', async () => {
    signedInMember('production', handlers());
    const { container } = renderApp('/o/exempel/settings/fields');

    const section = await screen.findByRole('region', { name: 'Status' });
    const row = within(section).getByText('Prospekt').closest('tr')!;
    expect(within(row).getByText('12')).toBeInTheDocument();
    expect(within(section).getAllByText('Aktiv')).toHaveLength(2);
    await expectNoA11yViolations(container);
  });

  it('deactivates an option in use after saying the records keep it', async () => {
    const patch = vi.fn(() => Response.json({ option: {} }));
    signedInMember(
      'production',
      handlers({ 'PATCH /api/o/exempel/field-options/prospect': patch }),
    );
    renderApp('/o/exempel/settings/fields');

    fireEvent.click(await screen.findByRole('button', { name: 'Redigera alternativ' }));
    fireEvent.click(screen.getByRole('button', { name: 'Inaktivera Prospekt' }));
    const dialog = await screen.findByRole('dialog', { name: 'Inaktivera Prospekt?' });
    expect(
      within(dialog).getByText('12 poster använder detta alternativ. De behåller värdet.'),
    ).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Inaktivera' }));

    await waitFor(() => expect(patch).toHaveBeenCalled());
    const [init] = patch.mock.calls[0] as unknown as [RequestInit];
    expect(JSON.parse(init.body as string)).toEqual({
      is_active: false,
      expected_updated_at: '2026-12-01T10:00:00Z',
    });
  });

  it('cannot deactivate a system option', async () => {
    signedInMember('production', handlers());
    renderApp('/o/exempel/settings/fields?flik=person');

    fireEvent.click(await screen.findByRole('button', { name: 'Redigera alternativ' }));
    const button = screen.getByRole('button', { name: 'Inaktivera Ej kontaktad' });
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute(
      'title',
      'Används av e-post och uppföljning och kan inte inaktiveras.',
    );
  });

  it('merges one tag into another', async () => {
    const merge = vi.fn(() => Response.json({ moved: 30 }));
    signedInMember('production', handlers({ 'POST /api/o/exempel/tags/t1/merge': merge }));
    renderApp('/o/exempel/settings/fields?flik=tags');

    fireEvent.click(
      await screen.findByRole('button', { name: 'Slå ihop grossister med en annan tagg' }),
    );
    const dialog = await screen.findByRole('dialog', { name: 'Slå ihop grossister' });
    fireEvent.change(within(dialog).getByLabelText('Slå ihop med'), { target: { value: 't2' } });
    expect(
      within(dialog).getByText(
        '30 poster får Grossist i stället för grossister. grossister hamnar i Papperskorgen.',
      ),
    ).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Slå ihop' }));

    await waitFor(() => expect(merge).toHaveBeenCalled());
    const [init] = merge.mock.calls[0] as unknown as [RequestInit];
    expect(JSON.parse(init.body as string)).toEqual({ into_tag_id: 't2' });
  });
});
