import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { Person } from '@/api/people';
import { formatFieldValue } from '@/components/timeline/formatFieldValue';
import { closeComposeDialog } from '@/features/mail/compose';
import { isValidEmail } from '@/features/people/EmailListEditor';
import { metaField } from '@/test/metaFields';
import { renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

const META = {
  entity_type: 'person',
  singular_key: 'entities.person.singular',
  definite_key: 'entities.person.definite',
  href_template: '/o/{org_slug}/people/{id}',
  ownable: 'owner_user_id',
  fields: [
    {
      name: 'outreach_status',
      type: 'select',
      label_key: 'fields.person.outreach_status.label',
      group_key: null,
      editor: 'select',
      sortable: true,
      filterable: true,
      editable: true,
      default_visible: true,
      width: null,
      computed: false,
      options: [
        { value: 'not_contacted', label: 'Ej kontaktad', is_default: true, is_active: true },
        { value: 'contacted', label: 'Kontaktad', is_default: false, is_active: true },
      ],
    },
  ],
};

const PERSON: Person = {
  id: 'p1',
  display_name: 'Åsa Öberg',
  first_name: 'Åsa',
  last_name: 'Öberg',
  job_title: 'Ekonomichef',
  company_id: 'c1',
  company: { id: 'c1', name: 'Nedlagda AB', deleted: true },
  linkedin_url: null,
  phone: null,
  mobile_phone: null,
  outreach_status: 'contacted',
  outreach_status_changed_at: null,
  preferred_language: 'sv',
  last_contacted_at: null,
  last_reply_at: null,
  description: null,
  owner_user_id: 'u2',
  owner: { id: 'u2', name: 'Bo Ek', active: false, read_only: false },
  emails: [{ id: 'e1', email: 'asa@nedlagda.test', is_primary: true, label: 'work' }],
  tags: [],
  created_at: '2026-11-30T10:00:00Z',
  updated_at: '2026-11-30T10:00:00Z',
};

const LIST = '/api/o/exempel/records/person?limit=50';

/** What the compose dialog loads for PERSON (#75). */
const COMPOSE = {
  contact: {
    id: 'p1',
    name: 'Åsa Öberg',
    preferred_language: 'sv',
    do_not_contact: false,
    emails: ['asa@nedlagda.test'],
    company: null,
  },
  colleagues: [],
  deals: [],
  mailbox: { state: 'none', email_address: null, detects_sent: false },
  recent_drafts: [],
  default_open_method: 'outlook_web',
};

// The record table's columns (#38) next to the form's select.
(META.fields as unknown[]).push(
  metaField('person', 'full_name', 'text'),
  metaField('person', 'company_id', 'relation', { relation_to: 'company' }),
  metaField('person', 'primary_email', 'text'),
  metaField('person', 'owner_user_id', 'user'),
);

function handlers(extra: Record<string, () => Response> = {}) {
  return {
    [`GET ${LIST}`]: () => Response.json({ rows: [PERSON], next_cursor: null, total_count: 1 }),
    'GET /api/o/exempel/meta/person': () => Response.json(META),
    'GET /api/o/exempel/members/assignable': () =>
      Response.json({
        members: [{ id: 'u1', name: 'Anna Berg', email: 'anna.berg@example.com', initials: 'AB' }],
      }),
    'GET /api/o/exempel/tags': () => Response.json({ tags: [] }),
    'GET /api/o/exempel/companies?limit=50&offset=0': () =>
      Response.json({ companies: [], total: 0, limit: 50, offset: 0 }),
    ...extra,
  };
}

function bodyOf(init: RequestInit | undefined) {
  return init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : undefined;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('PeoplePage', () => {
  it('lists people with company (borttaget), primary e-mail, status and inactive owner', async () => {
    signedInMember('production', handlers());
    renderApp('/o/exempel/people');

    const row = (await screen.findByText('Åsa Öberg')).closest('tr');
    const cells = within(row as HTMLElement);
    expect(cells.getByText('Nedlagda AB (borttaget)')).toBeInTheDocument();
    expect(cells.getByText('asa@nedlagda.test')).toBeInTheDocument();
    expect(cells.getByText('Kontaktad')).toBeInTheDocument();
    expect(cells.getByText('Bo Ek (inaktiv)')).toBeInTheDocument();
  });

  it('shows a Läsare the person read-only without "Ny kontaktperson"', async () => {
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
    const { router } = renderApp('/o/exempel/people');

    fireEvent.click((await screen.findByText('Kontaktad')).closest('td') as HTMLElement);

    expect(screen.queryByRole('button', { name: 'Ny kontaktperson' })).not.toBeInTheDocument();
    // No editors for a Läsare: the click opens the record page (#39).
    await waitFor(() => expect(router.state.location.pathname).toBe('/o/exempel/people/p1'));
  });
});

describe('PersonForm', () => {
  it('adds addresses, rejects invalid ones inline and sends the primary', async () => {
    const fetchMock = signedInMember(
      'production',
      handlers({
        'POST /api/o/exempel/people': () => Response.json({ person: PERSON }, { status: 201 }),
      }),
    );
    renderApp('/o/exempel/people');
    fireEvent.click(await screen.findByRole('button', { name: 'Ny kontaktperson' }));
    const dialog = screen.getByRole('dialog', { name: 'Ny kontaktperson' });
    fireEvent.change(within(dialog).getByLabelText('Förnamn'), { target: { value: 'Måns' } });
    const input = within(dialog).getByRole('textbox', { name: 'Ny e-postadress' });

    fireEvent.change(input, { target: { value: 'inte en adress' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Lägg till e-postadress' }));
    expect(within(dialog).getByText('Ogiltig e-postadress')).toBeInTheDocument();

    fireEvent.change(input, { target: { value: 'Mans@Exempel.test' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Lägg till e-postadress' }));
    fireEvent.change(input, { target: { value: 'mans.privat@example.com' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Lägg till e-postadress' }));
    // The first address is primary; make the second one primary instead.
    expect(
      within(dialog).getByRole('button', { name: 'Gör mans@exempel.test primär' }),
    ).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(
      within(dialog).getByRole('button', { name: 'Gör mans.privat@example.com primär' }),
    );
    fireEvent.click(within(dialog).getByRole('button', { name: 'Skapa kontaktperson' }));

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    const call = fetchMock.mock.calls.find(
      ([url, init]) => url === '/api/o/exempel/people' && init?.method === 'POST',
    );
    expect(bodyOf(call?.[1])).toMatchObject({
      first_name: 'Måns',
      emails: [
        { email: 'mans@exempel.test', is_primary: false, label: 'work' },
        { email: 'mans.privat@example.com', is_primary: true, label: 'work' },
      ],
    });
  });

  it('saves an address that was typed but not added in one click (#350)', async () => {
    const fetchMock = signedInMember(
      'production',
      handlers({
        'POST /api/o/exempel/people': () => Response.json({ person: PERSON }, { status: 201 }),
      }),
    );
    renderApp('/o/exempel/people');
    fireEvent.click(await screen.findByRole('button', { name: 'Ny kontaktperson' }));
    const dialog = screen.getByRole('dialog', { name: 'Ny kontaktperson' });
    fireEvent.change(within(dialog).getByLabelText('Förnamn'), { target: { value: 'Måns' } });
    const input = within(dialog).getByRole('textbox', { name: 'Ny e-postadress' });
    fireEvent.change(input, { target: { value: 'Mans@Exempel.test' } });

    // Mouse down on the button blurs the input: that must not grow the list and move
    // the button away from the pointer before mouse up.
    fireEvent.blur(input);
    expect(within(dialog).queryByRole('button', { name: /^Gör .* primär$/ })).toBeNull();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Skapa kontaktperson' }));

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    const posts = fetchMock.mock.calls.filter(
      ([url, init]) => url === '/api/o/exempel/people' && init?.method === 'POST',
    );
    expect(posts).toHaveLength(1);
    expect(bodyOf(posts[0]?.[1])).toMatchObject({
      first_name: 'Måns',
      emails: [{ email: 'mans@exempel.test', is_primary: true, label: 'work' }],
    });
  });

  it('does not save past an invalid address still in the input', async () => {
    const fetchMock = signedInMember(
      'production',
      handlers({
        'POST /api/o/exempel/people': () => Response.json({ person: PERSON }, { status: 201 }),
      }),
    );
    renderApp('/o/exempel/people');
    fireEvent.click(await screen.findByRole('button', { name: 'Ny kontaktperson' }));
    const dialog = screen.getByRole('dialog', { name: 'Ny kontaktperson' });
    fireEvent.change(within(dialog).getByLabelText('Förnamn'), { target: { value: 'Måns' } });
    const input = within(dialog).getByRole('textbox', { name: 'Ny e-postadress' });
    fireEvent.change(input, { target: { value: 'mans@exempel' } });

    fireEvent.click(within(dialog).getByRole('button', { name: 'Skapa kontaktperson' }));

    expect(within(dialog).getByText('Ogiltig e-postadress')).toBeInTheDocument();
    expect(input).toHaveAttribute('aria-invalid', 'true');
    expect(input).toHaveFocus();
    expect(
      fetchMock.mock.calls.some(
        ([url, init]) => url === '/api/o/exempel/people' && init?.method === 'POST',
      ),
    ).toBe(false);
  });

  it('adds the typed address when Spara is clicked in the inline e-mail editor', async () => {
    const fetchMock = signedInMember(
      'production',
      handlers({
        'POST /api/o/exempel/people/p1/emails': () => Response.json({ person: PERSON }),
      }),
    );
    renderApp('/o/exempel/people');
    const row = (await screen.findByText('Åsa Öberg')).closest('tr') as HTMLElement;
    fireEvent.click(within(row).getByText('asa@nedlagda.test'));
    const input = await screen.findByRole('textbox', { name: 'Ny e-postadress' });
    fireEvent.change(input, { target: { value: 'asa.privat@example.com' } });

    // No blur first: Spara itself takes the address in the input along.
    fireEvent.click(screen.getByRole('button', { name: 'Spara' }));

    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(
          ([url, init]) => url === '/api/o/exempel/people/p1/emails' && init?.method === 'POST',
        ),
      ).toBe(true),
    );
    const call = fetchMock.mock.calls.find(
      ([url, init]) => url === '/api/o/exempel/people/p1/emails' && init?.method === 'POST',
    );
    expect(bodyOf(call?.[1])).toEqual({
      email: 'asa.privat@example.com',
      label: 'work',
      is_primary: false,
    });
  });

  it('explains an address another person already uses', async () => {
    signedInMember(
      'production',
      handlers({
        'POST /api/o/exempel/people': () =>
          Response.json({ error: { code: 'email_taken', person_id: 'p9' } }, { status: 409 }),
      }),
    );
    renderApp('/o/exempel/people');
    fireEvent.click(await screen.findByRole('button', { name: 'Ny kontaktperson' }));
    const dialog = screen.getByRole('dialog', { name: 'Ny kontaktperson' });
    const input = within(dialog).getByRole('textbox', { name: 'Ny e-postadress' });
    fireEvent.change(input, { target: { value: 'upptagen@exempel.test' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Lägg till e-postadress' }));

    fireEvent.click(within(dialog).getByRole('button', { name: 'Skapa kontaktperson' }));

    expect(
      await within(dialog).findByText('E-postadressen används redan av en annan kontaktperson.'),
    ).toBeInTheDocument();
  });

  it('lets an admin lift a GDPR suppression with a reason and save again', async () => {
    let lifted = false;
    const lift = vi.fn(() => {
      lifted = true;
      return Response.json({ removed: true });
    });
    signedInMember(
      'production',
      handlers({
        'POST /api/o/exempel/people': () =>
          lifted
            ? Response.json({ person: PERSON }, { status: 201 })
            : Response.json(
                { error: { code: 'email_suppressed', email: 'atervand@exempel.test' } },
                { status: 409 },
              ),
        'POST /api/o/exempel/privacy/suppressions/remove': lift,
      }),
    );
    renderApp('/o/exempel/people');
    fireEvent.click(await screen.findByRole('button', { name: 'Ny kontaktperson' }));
    const dialog = screen.getByRole('dialog', { name: 'Ny kontaktperson' });
    const input = within(dialog).getByRole('textbox', { name: 'Ny e-postadress' });
    fireEvent.change(input, { target: { value: 'atervand@exempel.test' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Lägg till e-postadress' }));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Skapa kontaktperson' }));

    expect(
      await within(dialog).findByText('Den här adressen är spärrad efter en radering.'),
    ).toBeInTheDocument();
    const action = within(dialog).getByRole('button', { name: 'Häv spärren och spara' });
    expect(action).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText('Anledning till att häva spärren'), {
      target: { value: 'Personen har själv bett om att bli kund' },
    });
    fireEvent.click(action);

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(bodyOf((lift.mock.calls[0] as unknown as [RequestInit])[0])).toEqual({
      email: 'atervand@exempel.test',
      reason: 'Personen har själv bett om att bli kund',
    });
  });

  it('shows a member the suppression without a way around it', async () => {
    signedInMember('production', {
      ...handlers({
        'POST /api/o/exempel/people': () =>
          Response.json(
            { error: { code: 'email_suppressed', email: 'atervand@exempel.test' } },
            { status: 409 },
          ),
      }),
      'GET /api/o/exempel/context': () =>
        Response.json({
          ...TEST_ORG,
          membership: { role: 'member', title: null },
          permissions: TEST_ORG.permissions.filter((p) => p !== 'gdpr.erase'),
        }),
    });
    renderApp('/o/exempel/people');
    fireEvent.click(await screen.findByRole('button', { name: 'Ny kontaktperson' }));
    const dialog = screen.getByRole('dialog', { name: 'Ny kontaktperson' });
    const input = within(dialog).getByRole('textbox', { name: 'Ny e-postadress' });
    fireEvent.change(input, { target: { value: 'atervand@exempel.test' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Lägg till e-postadress' }));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Skapa kontaktperson' }));

    expect(
      await within(dialog).findByText('Den här adressen är spärrad efter en radering.'),
    ).toBeInTheDocument();
    expect(
      within(dialog).queryByRole('button', { name: 'Häv spärren och spara' }),
    ).not.toBeInTheDocument();
  });

  it('goes from a new contact straight to its first email', async () => {
    const fetchMock = signedInMember(
      'production',
      handlers({
        'POST /api/o/exempel/people': () => Response.json({ person: PERSON }, { status: 201 }),
        'GET /api/o/exempel/mail/compose/p1': () => Response.json(COMPOSE),
        'GET /api/o/exempel/email-templates': () => Response.json({ templates: [] }),
      }),
    );
    const created = () =>
      fetchMock.mock.calls.filter(
        ([url, init]) => url === '/api/o/exempel/people' && init?.method === 'POST',
      );
    renderApp('/o/exempel/people');
    fireEvent.click(await screen.findByRole('button', { name: 'Ny kontaktperson' }));
    const dialog = screen.getByRole('dialog', { name: 'Ny kontaktperson' });
    fireEvent.change(within(dialog).getByLabelText('Förnamn'), { target: { value: 'Åsa' } });
    const input = within(dialog).getByRole('textbox', { name: 'Ny e-postadress' });

    // Nobody to write to yet: asked for here, and nothing is saved.
    fireEvent.click(within(dialog).getByRole('button', { name: 'Skapa och skriv e-post' }));
    expect(within(dialog).getByText('Ange en e-postadress att skriva till.')).toBeInTheDocument();
    expect(input).toHaveFocus();
    expect(created()).toHaveLength(0);

    fireEvent.change(input, { target: { value: 'asa@nedlagda.test' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Skapa och skriv e-post' }));

    // The compose dialog takes the place of the form, for the contact just created.
    expect(await screen.findByRole('dialog', { name: 'Nytt e-postutkast' })).toBeInTheDocument();
    expect(screen.queryByRole('dialog', { name: 'Ny kontaktperson' })).toBeNull();
    expect(await screen.findByLabelText('Till')).toHaveValue('asa@nedlagda.test');
    expect(created()).toHaveLength(1);
    expect(bodyOf(created()[0]?.[1])).toMatchObject({
      first_name: 'Åsa',
      emails: [{ email: 'asa@nedlagda.test', is_primary: true, label: 'work' }],
    });
    act(() => closeComposeDialog());
  });

  it('saves a contact without an address after Skapa och skriv e-post asked for one', async () => {
    const fetchMock = signedInMember(
      'production',
      handlers({
        'POST /api/o/exempel/people': () => Response.json({ person: PERSON }, { status: 201 }),
      }),
    );
    renderApp('/o/exempel/people');
    fireEvent.click(await screen.findByRole('button', { name: 'Ny kontaktperson' }));
    const dialog = screen.getByRole('dialog', { name: 'Ny kontaktperson' });
    fireEvent.change(within(dialog).getByLabelText('Förnamn'), { target: { value: 'Åsa' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Skapa och skriv e-post' }));
    expect(within(dialog).getByText('Ange en e-postadress att skriva till.')).toBeInTheDocument();

    fireEvent.click(within(dialog).getByRole('button', { name: 'Skapa kontaktperson' }));

    // Saved as it is, and no email dialog follows.
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    const call = fetchMock.mock.calls.find(
      ([url, init]) => url === '/api/o/exempel/people' && init?.method === 'POST',
    );
    expect(bodyOf(call?.[1])).toMatchObject({ first_name: 'Åsa', emails: [] });
  });
});

describe('relation values on the timeline', () => {
  const ctx = {
    users: {},
    currency: 'SEK',
    timeZone: 'Europe/Stockholm',
    records: {
      c1: { name: 'Gamla AB', entity_type: 'company', deleted: false },
      c2: { name: 'Borta AB', entity_type: 'company', deleted: true },
    },
  };
  const meta = {
    type: 'relation' as const,
    label_key: 'fields.person.company.label',
    options: null,
  };

  it('shows the record name, "(borttaget)", or the stored value', () => {
    expect(formatFieldValue('c1', meta, ctx).text).toBe('Gamla AB');
    expect(formatFieldValue('c2', meta, ctx).text).toBe('Borta AB (borttaget)');
    expect(formatFieldValue('okänd', meta, ctx).text).toBe('okänd');
  });

  it('checks addresses like the server', () => {
    expect(isValidEmail('anna@exempel.test')).toBe(true);
    expect(isValidEmail('anna@exempel')).toBe(false);
    expect(isValidEmail('anna exempel.test')).toBe(false);
  });
});
