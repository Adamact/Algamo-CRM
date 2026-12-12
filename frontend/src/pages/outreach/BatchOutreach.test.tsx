import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { BatchDetail, BatchItem } from '@/api/outreachBatches';
import { BatchDraftsButton } from '@/features/batch-outreach/BatchDraftsButton';
import { createQueryClient } from '@/lib/queryClient';
import { OrgReactContext, type OrgContextValue } from '@/org/useOrg';
import { expectNoA11yViolations } from '@/test/a11y';
import { mockApi, renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

const API = '/api/o/exempel';

function item(overrides: Partial<BatchItem> = {}): BatchItem {
  return {
    id: 'i1',
    person: { id: 'p1', name: 'Karin Öberg' },
    to: 'karin@example.com',
    subject: 'Hej Karin',
    body_text: 'Hej Karin,\n\nVill ni vara med i år?',
    subject_overridden: false,
    body_overridden: false,
    missing: [],
    excluded: false,
    skip_reason: null,
    status: 'pending',
    error: null,
    attempts: 0,
    draft_id: 'd1',
    draft: null,
    follow_up_due: null,
    ...overrides,
  };
}

function batch(overrides: Partial<BatchDetail> = {}): BatchDetail {
  return {
    id: 'b1',
    name: 'Utskick 2026-12-12',
    status: 'preview',
    source: 'selection',
    template_id: 't1',
    saved_view_id: null,
    subject: 'Hej {kontakt.fornamn}',
    body: 'Hej {kontakt.fornamn}',
    counts: {},
    created_by: { id: 'u1', name: 'Anna Berg' },
    is_mine: true,
    created_at: '2026-12-12T09:00:00Z',
    started_at: null,
    finished_at: null,
    items: [],
    ...overrides,
  };
}

const MAILBOX = {
  state: 'connected',
  linked_here: true,
  link_id: 'l1',
  needs_reauth: false,
  sync_enabled: false,
  sync_failing: false,
  account: {
    id: 'a1',
    provider: 'microsoft',
    email_address: 'anna.berg@example.com',
    status: 'active',
    status_reason: null,
    last_synced_at: null,
  },
};

const TEMPLATE = {
  id: 't1',
  name: 'Inbjudan',
  purpose: 'outreach',
  attempt_number: null,
  language: 'sv',
  subject: 'Hej {kontakt.fornamn}',
  body: 'Hej {kontakt.fornamn}',
  is_default: true,
  created_at: '2026-12-01T09:00:00Z',
  updated_at: '2026-12-01T09:00:00Z',
  updated_by_user_id: null,
  deleted_at: null,
};

function json(init: RequestInit | undefined): Record<string, unknown> {
  return JSON.parse(String(init?.body ?? '{}')) as Record<string, unknown>;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('Utskick wizard (#145)', () => {
  it('goes from the recipients to "Skapa 1 utkast" and never offers to send', async () => {
    const karin = item();
    const lars = item({
      id: 'i2',
      person: { id: 'p2', name: 'Lars Nyström' },
      to: 'lars@example.com',
      subject: 'Hej ',
      body_text: 'Hej ,',
      missing: ['kontakt.fornamn'],
      skip_reason: 'missing_variable',
    });
    const preview = batch({ items: [karin, lars] });
    const requests: Record<string, Record<string, unknown>> = {};
    signedInMember('production', {
      [`POST ${API}/outreach-batches/recipients`]: (init) => {
        requests.recipients = json(init);
        return Response.json({
          max: 50,
          recipients: [
            { person: karin.person, to: karin.to, skip_reason: null },
            { person: lars.person, to: lars.to, skip_reason: null },
            {
              person: { id: 'p3', name: 'Eva Lind' },
              to: 'eva@example.com',
              skip_reason: 'do_not_contact',
            },
          ],
        });
      },
      [`GET ${API}/email-templates`]: () => Response.json({ templates: [TEMPLATE] }),
      [`GET ${API}/email-templates/variables`]: () =>
        Response.json({
          variables: [{ key: 'kontakt.fornamn', label_sv: 'Kontaktens förnamn' }],
        }),
      [`POST ${API}/outreach-batches`]: (init) => {
        requests.preview = json(init);
        return Response.json({ batch: preview }, { status: 201 });
      },
      [`PATCH ${API}/outreach-batches/b1/items/i2`]: (init) => {
        requests.patch = json(init);
        return Response.json({
          item: { ...lars, excluded: true, skip_reason: 'excluded_by_user' },
          counts: { included: 1, skipped: 1, missing: 0, created: 0, failed: 0, pending: 1 },
        });
      },
      [`POST ${API}/outreach-batches/b1/start`]: () =>
        Response.json({ batch: { ...preview, status: 'queued' } }),
      [`GET ${API}/outreach-batches/b1`]: () =>
        Response.json({ batch: { ...preview, status: 'queued' } }),
    });
    const { container, router } = renderApp({
      pathname: '/o/exempel/utskick/ny',
      state: { source: { entity: 'person', selection: { ids: ['p1', 'p2', 'p3'] } } },
    });

    // Steg 1, Mottagare: who gets a draft and who is skipped, and why.
    expect(await screen.findByText('2 får ett utkast')).toBeTruthy();
    expect(screen.getByText('1 hoppas över')).toBeTruthy();
    expect(screen.getByRole('heading', { name: 'Kontakta inte (1)' })).toBeTruthy();
    expect(screen.getByRole('link', { name: 'Eva Lind' }).getAttribute('href')).toBe(
      '/o/exempel/people/p3',
    );
    expect(requests.recipients).toEqual({ entity_type: 'person', ids: ['p1', 'p2', 'p3'] });
    await expectNoA11yViolations(container);
    fireEvent.click(screen.getByRole('button', { name: 'Nästa' }));

    // Steg 2, Mall.
    const select = await screen.findByLabelText('Mall');
    await screen.findByRole('option', { name: 'Inbjudan (Första kontakt)' });
    fireEvent.change(select, { target: { value: 't1' } });
    fireEvent.click(screen.getByRole('button', { name: 'Nästa' }));

    // Steg 3, Förhandsgranska: Lars lacks a first name; continuing waits for a fix.
    expect(await screen.findByText('Vill ni vara med i år?', { exact: false })).toBeTruthy();
    expect(requests.preview).toMatchObject({ ids: ['p1', 'p2', 'p3'], template_id: 't1' });
    expect(screen.getByRole('alert').textContent).toContain('1 kontakt saknar en uppgift');
    expect(screen.getByRole('button', { name: 'Nästa' }).hasAttribute('disabled')).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: /Lars Nyström/ }));
    expect(screen.getByText('Saknar Kontaktens förnamn', { exact: false })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Uteslut' }));
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Nästa' }).hasAttribute('disabled')).toBe(false),
    );
    expect(requests.patch).toEqual({ excluded: true });
    fireEvent.click(screen.getByRole('button', { name: 'Nästa' }));

    // Steg 4, Bekräfta: the sending limits, and a button that creates drafts.
    expect(screen.getByText('Skicka i lugn takt.')).toBeTruthy();
    expect(screen.queryByRole('button', { name: /^Skicka/ })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Skapa 1 utkast' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/o/exempel/utskick/b1'));
  });

  it('says how to narrow a selection that is too large', async () => {
    signedInMember('production', {
      [`POST ${API}/outreach-batches/recipients`]: () =>
        Response.json(
          { error: { code: 'batch_too_large', max: 50, request_id: 'r' } },
          { status: 422 },
        ),
    });
    renderApp({
      pathname: '/o/exempel/utskick/ny',
      state: {
        source: {
          entity: 'company',
          selection: { filter_snapshot: { search: 'AB', filters: [] } },
        },
      },
    });
    expect((await screen.findByRole('alert')).textContent).toBe(
      'Högst 50 mottagare per utskick – minska urvalet.',
    );
  });
});

describe('Utskick report (#145)', () => {
  it('shows what was created, skipped and failed, and retries the failed ones', async () => {
    const report = batch({
      status: 'completed_with_errors',
      items: [
        item({
          status: 'created',
          draft: {
            id: 'd1',
            status: 'sent',
            sent_at: '2026-12-12T10:00:00Z',
            replied: true,
            url: 'https://outlook.office.com/mail/drafts/id/d1',
          },
          follow_up_due: '2026-12-19',
        }),
        item({
          id: 'i2',
          person: { id: 'p2', name: 'Eva Lind' },
          status: 'skipped',
          skip_reason: 'do_not_contact',
        }),
        item({
          id: 'i3',
          person: { id: 'p3', name: 'Lars Nyström' },
          status: 'failed',
          error: 'needs_reauth',
        }),
      ],
    });
    let retried = false;
    signedInMember('production', {
      [`GET ${API}/outreach-batches/b1`]: () => Response.json({ batch: report }),
      [`POST ${API}/outreach-batches/b1/retry-failed`]: () => {
        retried = true;
        return Response.json({ batch: { ...report, status: 'queued' } });
      },
    });
    const { container } = renderApp('/o/exempel/utskick/b1');

    const created = (await screen.findByRole('heading', { name: 'Skapade (1)' })).parentElement!;
    expect(within(created).getByText('Svar mottaget')).toBeTruthy();
    expect(within(created).getByRole('link', { name: 'Öppna i Outlook' })).toBeTruthy();
    const skipped = screen.getByRole('heading', { name: 'Hoppades över (1)' }).parentElement!;
    expect(within(skipped).getByText('Kontakta inte')).toBeTruthy();
    const failed = screen.getByRole('heading', { name: 'Misslyckades (1)' }).parentElement!;
    expect(within(failed).getByText('Outlook behöver anslutas igen')).toBeTruthy();
    await expectNoA11yViolations(container);

    fireEvent.click(screen.getByRole('button', { name: 'Försök igen med de misslyckade' }));
    await waitFor(() => expect(retried).toBe(true));
  });

  it('lists my batches with their result', async () => {
    signedInMember('production', {
      [`GET ${API}/outreach-batches`]: () =>
        Response.json({
          batches: [
            batch({
              status: 'completed',
              counts: { created: 8, skipped: 2, failed: 0 },
            }),
          ],
        }),
    });
    renderApp('/o/exempel/utskick');
    const link = await screen.findByRole('link', { name: 'Utskick 2026-12-12' });
    expect(link.getAttribute('href')).toBe('/o/exempel/utskick/b1');
    expect(screen.getByText('8 skapade · 2 överhoppade · 0 misslyckade')).toBeTruthy();
    expect(screen.getByRole('link', { name: 'Utskick' }).getAttribute('href')).toBe(
      '/o/exempel/utskick',
    );
  });
});

describe('Skapa utkast för flera (#145)', () => {
  function renderButton() {
    const router = createMemoryRouter(
      [
        {
          path: '*',
          element: (
            <OrgReactContext.Provider value={TEST_ORG as unknown as OrgContextValue}>
              <BatchDraftsButton
                source={{ entity: 'person', selection: { ids: ['p1'] } }}
                label="Skapa utkast för flera"
              />
            </OrgReactContext.Provider>
          ),
        },
      ],
      { initialEntries: ['/o/exempel/people'] },
    );
    render(
      <QueryClientProvider client={createQueryClient()}>
        <RouterProvider router={router} />
      </QueryClientProvider>,
    );
    return router;
  }

  it('is unavailable until Outlook is connected, and says where to connect it', async () => {
    mockApi({
      [`GET ${API}/mail/account`]: () =>
        Response.json({ ...MAILBOX, state: 'not_connected', linked_here: false, account: null }),
    });
    const router = renderButton();
    const button = screen.getByRole('button', { name: 'Skapa utkast för flera' });
    await waitFor(() =>
      expect(button.getAttribute('title')).toBe(
        'Anslut Outlook under Inställningar → E-post för att skapa utkast',
      ),
    );
    expect(button.getAttribute('aria-disabled')).toBe('true');
    fireEvent.click(button);
    expect(router.state.location.pathname).toBe('/o/exempel/people');
  });

  it('opens the wizard with the selection', async () => {
    mockApi({ [`GET ${API}/mail/account`]: () => Response.json(MAILBOX) });
    const router = renderButton();
    const button = screen.getByRole('button', { name: 'Skapa utkast för flera' });
    await waitFor(() => expect(button.getAttribute('aria-disabled')).toBeNull());
    fireEvent.click(button);
    expect(router.state.location.pathname).toBe('/o/exempel/utskick/ny');
    expect(router.state.location.state).toEqual({
      source: { entity: 'person', selection: { ids: ['p1'] } },
    });
  });
});
