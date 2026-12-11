import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { RecordRow } from '@/api/records';
import { type CommandContext, getCommands } from '@/components/command-menu/registry';
import { headerActionsFor } from '@/features/record-page/recordTabs';
import { OrgReactContext, type OrgContextValue } from '@/org/useOrg';
import { metaField } from '@/test/metaFields';
import { renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

import { composeOptionsFor } from './register';
import { closeComposeDialog, getRequest } from './store';

const BASE = '/api/o/exempel';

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
