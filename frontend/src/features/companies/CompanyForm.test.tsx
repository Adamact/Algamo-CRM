import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { Company } from '@/api/companies';
import { domainFrom } from '@/features/companies/CompanyForm';
import { checkDigit } from '@/lib/orgNumber';
import { metaField } from '@/test/metaFields';
import { renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

// Fictional organisationsnummer computed at runtime (R2): first digit 4 is unallocated.
const BASE = '462000123';
const FULL = BASE + checkDigit(BASE);
const FORMATTED = `${FULL.slice(0, 6)}-${FULL.slice(6)}`;
const WRONG = `${FULL.slice(0, 9)}${(Number(FULL[9]) + 1) % 10}`;
const PERSONAL = '800101123' + checkDigit('800101123');

const META = {
  entity_type: 'company',
  singular_key: 'entities.company.singular',
  definite_key: 'entities.company.definite',
  href_template: '/o/{org_slug}/companies/{id}',
  ownable: 'owner_user_id',
  fields: ['status', 'industry', 'lead_source'].map((name) => ({
    name,
    type: 'select',
    label_key: `fields.company.${name}.label`,
    group_key: null,
    editor: 'select',
    sortable: true,
    filterable: true,
    editable: true,
    default_visible: true,
    width: null,
    computed: false,
    options:
      name === 'status'
        ? [
            { value: 'lead', label: 'Lead', is_default: true, is_active: true },
            { value: 'customer', label: 'Kund', is_default: false, is_active: true },
          ]
        : [{ value: 'other', label: 'Annat', is_default: false, is_active: true }],
  })),
};

const COMPANY: Company = {
  id: 'c1',
  name: 'Exempelgrossisten AB',
  org_number: FULL,
  org_number_formatted: FORMATTED,
  domain: 'exempelgrossisten.test',
  website_url: null,
  industry: null,
  status: 'customer',
  lead_source: null,
  lead_source_detail: null,
  phone: null,
  phone_display: null,
  address_line1: null,
  address_line2: null,
  postal_code: null,
  city: 'Malmö',
  country: 'SE',
  linkedin_url: null,
  description: null,
  owner_user_id: 'u1',
  owner: { id: 'u1', name: 'Anna Berg', active: true, read_only: false },
  tags: [{ id: 't1', name: 'Grossist', color: null }],
  created_at: '2026-11-30T10:00:00Z',
  updated_at: '2026-11-30T10:00:00Z',
};

const LIST = '/api/o/exempel/records/company?limit=50';

// The record table's columns (#38) next to the form's selects.
(META.fields as unknown[]).push(
  metaField('company', 'name', 'text'),
  metaField('company', 'city', 'text'),
  metaField('company', 'owner_user_id', 'user'),
  metaField('company', 'tags', 'tags', { sortable: false }),
);

function handlers(extra: Record<string, () => Response> = {}) {
  return {
    [`GET ${LIST}`]: () => Response.json({ rows: [COMPANY], next_cursor: null, total_count: 1 }),
    'GET /api/o/exempel/meta/company': () => Response.json(META),
    'GET /api/o/exempel/members/assignable': () =>
      Response.json({
        members: [{ id: 'u1', name: 'Anna Berg', email: 'anna.berg@example.com', initials: 'AB' }],
      }),
    'GET /api/o/exempel/tags': () =>
      Response.json({ tags: [{ id: 't1', name: 'Grossist', color: null }] }),
    ...extra,
  };
}

function bodyOf(init: RequestInit | undefined) {
  return init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : undefined;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

async function openNew() {
  fireEvent.click(await screen.findByRole('button', { name: 'Nytt företag' }));
  return screen.getByRole('dialog', { name: 'Nytt företag' });
}

describe('CompaniesPage', () => {
  it('lists companies with status label, owner and tags', async () => {
    signedInMember('production', handlers());
    renderApp('/o/exempel/companies');

    const row = (await screen.findByText('Exempelgrossisten AB')).closest('tr');
    expect(row).not.toBeNull();
    const cells = within(row as HTMLElement);
    expect(screen.getByText('1 företag')).toBeInTheDocument();
    expect(cells.getByText('Kund')).toBeInTheDocument();
    expect(cells.getByText('Malmö')).toBeInTheDocument();
    expect(cells.getByText('Anna Berg')).toBeInTheDocument();
    expect(cells.getByText('Grossist')).toBeInTheDocument();
  });

  it('hides "Nytt företag" from a Läsare and shows the form read-only', async () => {
    signedInMember(
      'production',
      handlers({
        'GET /api/o/exempel/context': () =>
          Response.json({
            ...TEST_ORG,
            membership: { role: 'read_only', title: null },
            permissions: ['records.read', 'members.read'],
          }),
      }),
    );
    renderApp('/o/exempel/companies');

    fireEvent.click((await screen.findByText('Exempelgrossisten AB')).closest('tr') as HTMLElement);

    expect(screen.queryByRole('button', { name: 'Nytt företag' })).not.toBeInTheDocument();
    const dialog = screen.getByRole('dialog', { name: 'Exempelgrossisten AB' });
    expect(within(dialog).getByLabelText('Namn')).toBeDisabled();
    expect(within(dialog).queryByRole('button', { name: 'Spara' })).not.toBeInTheDocument();
    expect(within(dialog).queryByRole('button', { name: 'Ta bort' })).not.toBeInTheDocument();
  });
});

describe('CompanyForm', () => {
  it('formats the organisationsnummer on blur and explains mistakes', async () => {
    signedInMember('production', handlers());
    renderApp('/o/exempel/companies');
    const dialog = await openNew();
    const orgNumber = within(dialog).getByLabelText('Organisationsnummer');

    fireEvent.change(orgNumber, { target: { value: `16${FULL}` } });
    fireEvent.blur(orgNumber);
    expect(orgNumber).toHaveValue(FORMATTED);

    fireEvent.change(orgNumber, { target: { value: '12345' } });
    fireEvent.blur(orgNumber);
    expect(
      within(dialog).getByText('Organisationsnummer ska ha 10 siffror (NNNNNN-NNNN).'),
    ).toBeInTheDocument();

    fireEvent.change(orgNumber, { target: { value: WRONG } });
    fireEvent.blur(orgNumber);
    expect(
      within(dialog).getByText('Ogiltigt organisationsnummer – kontrollera siffrorna.'),
    ).toBeInTheDocument();
  });

  it('asks before saving a personnummer and sends the confirmation', async () => {
    const fetchMock = signedInMember(
      'production',
      handlers({
        'POST /api/o/exempel/companies': () =>
          Response.json({ company: { ...COMPANY, tags: [] } }, { status: 201 }),
      }),
    );
    renderApp('/o/exempel/companies');
    const dialog = await openNew();
    fireEvent.change(within(dialog).getByLabelText('Namn'), {
      target: { value: 'Enskild Firma' },
    });
    const orgNumber = within(dialog).getByLabelText('Organisationsnummer');
    fireEvent.change(orgNumber, { target: { value: PERSONAL } });
    fireEvent.blur(orgNumber);

    expect(
      within(dialog).getByText(
        'Detta ser ut som ett personnummer (enskild firma). Spara det bara om det behövs.',
      ),
    ).toBeInTheDocument();
    const save = within(dialog).getByRole('button', { name: 'Skapa företag' });
    expect(save).toBeDisabled();
    fireEvent.click(within(dialog).getByLabelText('Jag vill spara personnumret'));
    fireEvent.click(save);

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    const call = fetchMock.mock.calls.find(
      ([url, init]) => url === '/api/o/exempel/companies' && init?.method === 'POST',
    );
    expect(bodyOf(call?.[1])).toMatchObject({
      name: 'Enskild Firma',
      confirm_personal_number: true,
      owner_user_id: 'u1',
    });
  });

  it('derives the domain from the website and offers restore for a deleted duplicate', async () => {
    signedInMember(
      'production',
      handlers({
        'POST /api/o/exempel/companies': () =>
          Response.json(
            { error: { code: 'org_number_deleted', restore_candidate_id: 'gammal' } },
            { status: 409 },
          ),
        'POST /api/o/exempel/companies/gammal/restore': () => Response.json({ company: COMPANY }),
      }),
    );
    renderApp('/o/exempel/companies');
    const dialog = await openNew();
    fireEvent.change(within(dialog).getByLabelText('Namn'), { target: { value: 'Igen AB' } });
    const website = within(dialog).getByLabelText('Webbplats');
    fireEvent.change(website, { target: { value: 'https://www.igen.test/om' } });
    fireEvent.blur(website);
    expect(within(dialog).getByLabelText('Domän')).toHaveValue('igen.test');

    fireEvent.click(within(dialog).getByRole('button', { name: 'Skapa företag' }));

    expect(
      await within(dialog).findByText('Ett borttaget företag har detta organisationsnummer.'),
    ).toBeInTheDocument();
    fireEvent.click(
      within(dialog).getByRole('button', { name: 'Återställ det borttagna företaget' }),
    );
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  it('domainFrom strips scheme, www and path', () => {
    expect(domainFrom('https://www.Exempel.test/a?b=1')).toBe('exempel.test');
    expect(domainFrom('exempel.test')).toBe('exempel.test');
    expect(domainFrom('  ')).toBeNull();
    expect(domainFrom('http://')).toBeNull();
  });
});
