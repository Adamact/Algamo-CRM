import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { RecordRow } from '@/api/records';
import { type CommandContext, getCommands } from '@/components/command-menu/registry';
import { headerActionsFor } from '@/features/record-page/recordTabs';
import { OrgReactContext, type OrgContextValue } from '@/org/useOrg';
import { metaField } from '@/test/metaFields';
import { renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

import { composeOptionsFor } from './register';
import { closeComposeDialog, getRequest, openComposeDialog } from './store';

const BASE = '/api/o/exempel';

type Handler = (init: RequestInit | undefined) => Response | Promise<Response>;

function row(extra: Record<string, unknown>): RecordRow {
  return { id: 'r1', ...extra } as unknown as RecordRow;
}

function requested() {
  const request = getRequest();
  if (!request) return null;
  const options: Record<string, unknown> = { ...request };
  delete options.key;
  return options;
}

afterEach(() => {
  act(() => closeComposeDialog());
  vi.unstubAllGlobals();
});

describe('Skriv e-post entry points (#75)', () => {
  it('maps each record page to the contact to write to', () => {
    expect(composeOptionsFor('person', row({ id: 'p1' }))).toEqual({ contactId: 'p1' });
    // A company: the dialog asks which of its contacts.
    expect(composeOptionsFor('company', row({ id: 'c1' }))).toEqual({ companyId: 'c1' });
    // A deal: its contact person by default, linked to the deal.
    expect(
      composeOptionsFor(
        'deal',
        row({ id: 'd1', primary_contact: { id: 'p1' }, company: { id: 'c1' } }),
      ),
    ).toEqual({ dealId: 'd1', contactId: 'p1', companyId: 'c1' });
    expect(
      composeOptionsFor('deal', row({ id: 'd1', primary_contact: null, company: null })),
    ).toEqual({ dealId: 'd1', contactId: undefined, companyId: undefined });
  });

  it.each(['person', 'company', 'deal'] as const)(
    'adds Skriv e-post to the %s page header',
    (entity) => {
      const action = headerActionsFor(entity).find((item) => item.id === 'compose-email');
      expect(action).toBeDefined();
      render(
        <OrgReactContext.Provider value={TEST_ORG as unknown as OrgContextValue}>
          {action?.render({ entity, record: row({ id: 'x1', deleted_at: null }) })}
        </OrgReactContext.Provider>,
      );
      fireEvent.click(screen.getByRole('button', { name: 'Skriv e-post' }));
      expect(requested()).toMatchObject(
        entity === 'person'
          ? { contactId: 'x1' }
          : entity === 'company'
            ? { companyId: 'x1' }
            : { dealId: 'x1' },
      );
    },
  );

  it('offers nothing on a record in the Papperskorg, or to a read-only member', () => {
    const action = headerActionsFor('person').find((item) => item.id === 'compose-email');
    const { unmount } = render(
      <OrgReactContext.Provider value={TEST_ORG as unknown as OrgContextValue}>
        {action?.render({ entity: 'person', record: row({ deleted_at: '2026-12-01T10:00:00Z' }) })}
      </OrgReactContext.Provider>,
    );
    expect(screen.queryByRole('button', { name: 'Skriv e-post' })).toBeNull();
    unmount();
    render(
      <OrgReactContext.Provider
        value={{ ...TEST_ORG, permissions: ['records.read'] } as unknown as OrgContextValue}
      >
        {action?.render({ entity: 'person', record: row({ deleted_at: null }) })}
      </OrgReactContext.Provider>,
    );
    expect(screen.queryByRole('button', { name: 'Skriv e-post' })).toBeNull();
  });

  it('registers the ⌘K command Skriv e-post till…', () => {
    const command = getCommands().find((item) => item.id === 'mail.compose');
    expect(command?.labelKey).toBe('commandMenu.commands.composeEmail');
    const ctx = (record: Partial<CommandContext['record']> | null, write = true) =>
      ({ can: () => write, record }) as unknown as CommandContext;

    expect(command?.isVisible?.(ctx(null, false))).toBe(false);
    expect(command?.isVisible?.(ctx(null))).toBe(true);

    void command?.run(ctx({ entityType: 'person', id: 'p1' }));
    expect(requested()).toEqual({ contactId: 'p1' });
    void command?.run(ctx({ entityType: 'company', id: 'c1' }));
    expect(requested()).toEqual({ companyId: 'c1' });
    void command?.run(ctx({ entityType: 'deal', id: 'd1' }));
    expect(requested()).toEqual({ dealId: 'd1' });
    // Anywhere else: the dialog starts with a contact search.
    void command?.run(ctx(null));
    expect(requested()).toEqual({});
  });

  it('opens the dialog from a row of the Kontaktpersoner table', async () => {
    signedInMember('production', {
      [`GET ${BASE}/meta/person`]: () =>
        Response.json({
          entity_type: 'person',
          singular_key: 'entities.person.singular',
          definite_key: 'entities.person.definite',
          href_template: '/o/{org_slug}/people/{id}',
          ownable: 'owner_user_id',
          fields: [metaField('person', 'full_name', 'text')],
        }),
      [`GET ${BASE}/records/person`]: () =>
        Response.json({
          rows: [{ id: 'p1', display_name: 'Åsa Öberg', full_name: 'Åsa Öberg', tags: [] }],
          next_cursor: null,
          total_count: 1,
        }),
      [`GET ${BASE}/mail/compose/p1`]: () =>
        Response.json({
          contact: {
            id: 'p1',
            name: 'Åsa Öberg',
            preferred_language: 'sv',
            do_not_contact: false,
            emails: ['asa.oberg@example.com'],
            company: null,
          },
          colleagues: [],
          deals: [],
          mailbox: { state: 'none', email_address: null, detects_sent: false },
          recent_drafts: [],
          default_open_method: 'outlook_web',
        }),
      [`GET ${BASE}/email-templates`]: () => Response.json({ templates: [] }),
    });
    const { router } = renderApp('/o/exempel/people');

    fireEvent.click(await screen.findByRole('button', { name: 'Skriv e-post till Åsa Öberg' }));
    expect(await screen.findByRole('dialog', { name: 'Nytt e-postutkast' })).toBeInTheDocument();
    expect(await screen.findByLabelText('Till')).toHaveValue('asa.oberg@example.com');
    // The row itself was not opened.
    expect(router.state.location.pathname).toBe('/o/exempel/people');
  });
});

describe('Skriv e-post from a company', () => {
  const PERSON_META = {
    entity_type: 'person',
    singular_key: 'entities.person.singular',
    definite_key: 'entities.person.definite',
    href_template: '/o/{org_slug}/people/{id}',
    ownable: 'owner_user_id',
    fields: [metaField('person', 'full_name', 'text')],
  };
  const contact = (id: string, name: string) => ({
    id,
    display_name: name,
    full_name: name,
    tags: [],
  });
  const composeFor = (id: string, name: string, email: string) => () =>
    Response.json({
      contact: {
        id,
        name,
        preferred_language: 'sv',
        do_not_contact: false,
        emails: [email],
        company: { id: 'c1', name: 'Exempel AB' },
      },
      colleagues: [],
      deals: [],
      mailbox: { state: 'none', email_address: null, detects_sent: false },
      recent_drafts: [],
      default_open_method: 'outlook_web',
    });

  function company(contacts: ReturnType<typeof contact>[], extra: Record<string, Handler> = {}) {
    return signedInMember('production', {
      [`GET ${BASE}/meta/person`]: () => Response.json(PERSON_META),
      [`GET ${BASE}/records/person`]: () =>
        Response.json({ rows: contacts, next_cursor: null, total_count: contacts.length }),
      [`GET ${BASE}/email-templates`]: () => Response.json({ templates: [] }),
      ...extra,
    });
  }

  it('writes to the only contact without asking which', async () => {
    company([contact('p1', 'Åsa Öberg')], {
      [`GET ${BASE}/mail/compose/p1`]: composeFor('p1', 'Åsa Öberg', 'asa.oberg@example.com'),
    });
    renderApp('/o/exempel/people');
    await screen.findByText('Åsa Öberg');

    act(() => openComposeDialog({ companyId: 'c1' }));

    expect(await screen.findByRole('dialog', { name: 'Nytt e-postutkast' })).toBeInTheDocument();
    expect(await screen.findByLabelText('Till')).toHaveValue('asa.oberg@example.com');
  });

  it('asks which contact when the company has several', async () => {
    company([contact('p1', 'Åsa Öberg'), contact('p2', 'Bo Ek')], {
      [`GET ${BASE}/mail/compose/p2`]: composeFor('p2', 'Bo Ek', 'bo.ek@example.com'),
    });
    renderApp('/o/exempel/people');
    await screen.findByText('Åsa Öberg');

    act(() => openComposeDialog({ companyId: 'c1' }));

    const picker = await screen.findByRole('dialog', { name: 'Välj kontaktperson' });
    fireEvent.click(await within(picker).findByRole('button', { name: 'Bo Ek' }));
    expect(await screen.findByLabelText('Till')).toHaveValue('bo.ek@example.com');
  });

  it('adds the first contact of a company without any and goes on to the email', async () => {
    const fetchMock = company([], {
      [`GET ${BASE}/companies/c1`]: () =>
        Response.json({ company: { id: 'c1', name: 'Exempel AB' } }),
      [`GET ${BASE}/tags`]: () => Response.json({ tags: [] }),
      [`POST ${BASE}/people`]: () =>
        Response.json(
          { person: { id: 'p9', display_name: 'Måns Ek', emails: [], tags: [] } },
          { status: 201 },
        ),
      [`GET ${BASE}/mail/compose/p9`]: composeFor('p9', 'Måns Ek', 'mans.ek@example.com'),
    });
    renderApp('/o/exempel/people');
    await screen.findByText('Inga kontaktpersoner ännu.');

    act(() => openComposeDialog({ companyId: 'c1' }));

    const picker = await screen.findByRole('dialog', { name: 'Välj kontaktperson' });
    expect(await within(picker).findByText('Företaget har inga kontaktpersoner.')).toBeVisible();
    fireEvent.click(within(picker).getByRole('button', { name: 'Ny kontaktperson' }));

    // The new contact belongs to the company, and its only save goes on to the email.
    const form = await screen.findByRole('dialog', { name: 'Ny kontaktperson' });
    expect(screen.queryByRole('dialog', { name: 'Välj kontaktperson' })).toBeNull();
    expect(within(form).getByText('Exempel AB')).toBeInTheDocument();
    expect(within(form).queryByRole('button', { name: 'Skapa kontaktperson' })).toBeNull();
    fireEvent.change(within(form).getByLabelText('Förnamn'), { target: { value: 'Måns' } });
    fireEvent.change(within(form).getByRole('textbox', { name: 'Ny e-postadress' }), {
      target: { value: 'mans.ek@example.com' },
    });
    fireEvent.click(within(form).getByRole('button', { name: 'Skapa och skriv e-post' }));

    expect(await screen.findByRole('dialog', { name: 'Nytt e-postutkast' })).toBeInTheDocument();
    expect(await screen.findByLabelText('Till')).toHaveValue('mans.ek@example.com');
    const post = fetchMock.mock.calls.find(
      ([url, init]) => url === `${BASE}/people` && init?.method === 'POST',
    );
    expect(JSON.parse(String(post?.[1]?.body))).toMatchObject({
      first_name: 'Måns',
      company_id: 'c1',
      emails: [{ email: 'mans.ek@example.com', is_primary: true, label: 'work' }],
    });
  });

  it('goes back to the choice when Ny kontaktperson is cancelled', async () => {
    company([contact('p1', 'Åsa Öberg'), contact('p2', 'Bo Ek')], {
      [`GET ${BASE}/companies/c1`]: () =>
        Response.json({ company: { id: 'c1', name: 'Exempel AB' } }),
      [`GET ${BASE}/tags`]: () => Response.json({ tags: [] }),
    });
    renderApp('/o/exempel/people');
    await screen.findByText('Åsa Öberg');
    act(() => openComposeDialog({ companyId: 'c1' }));

    const picker = await screen.findByRole('dialog', { name: 'Välj kontaktperson' });
    fireEvent.click(within(picker).getByRole('button', { name: 'Ny kontaktperson' }));
    const form = await screen.findByRole('dialog', { name: 'Ny kontaktperson' });
    fireEvent.click(within(form).getByRole('button', { name: 'Avbryt' }));

    expect(await screen.findByRole('dialog', { name: 'Välj kontaktperson' })).toBeInTheDocument();
  });
});
