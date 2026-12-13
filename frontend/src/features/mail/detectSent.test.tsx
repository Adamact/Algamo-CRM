import { type QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ToastProvider } from '@/components/toast/Toast';
import { createQueryClient } from '@/lib/queryClient';
import { OrgReactContext, type OrgContextValue } from '@/org/useOrg';
import { mockApi, renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

import { ComposeDialog } from './compose/ComposeDialog';
import { PendingDraftChip } from './PendingDraftChip';

vi.mock('./compose/openDraft', async (original) => ({
  ...(await original<typeof import('./compose/openDraft')>()),
  downloadFile: vi.fn(),
  openMailto: vi.fn(),
}));

const BASE = '/api/o/exempel';

function draft(id: string, status: string, subject = 'Sponsring 2027') {
  return {
    id,
    user_id: 'u1',
    contact_id: 'p1',
    subject,
    open_method: 'eml',
    status,
    status_reason: null,
    sent_at: null,
    created_at: '2026-12-01T10:00:00Z',
    match_method: null,
    url: null,
  };
}

function Providers({
  children,
  permissions = TEST_ORG.permissions,
  client = createQueryClient(),
}: {
  children: React.ReactNode;
  permissions?: string[];
  client?: QueryClient;
}) {
  return (
    <QueryClientProvider client={client}>
      <OrgReactContext.Provider value={{ ...TEST_ORG, permissions } as unknown as OrgContextValue}>
        <ToastProvider>
          <MemoryRouter>{children}</MemoryRouter>
        </ToastProvider>
      </OrgReactContext.Provider>
    </QueryClientProvider>
  );
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('PendingDraftChip (#81)', () => {
  it('lists the drafts that are not sent yet and marks one as sent', async () => {
    let drafts = [draft('d1', 'created'), draft('d2', 'sent'), draft('d3', 'abandoned')];
    const fetch = mockApi({
      [`GET ${BASE}/mail/drafts`]: () => Response.json({ drafts }),
      [`POST ${BASE}/mail/drafts/d1/mark-sent`]: () => {
        drafts = [draft('d1', 'sent'), draft('d2', 'sent')];
        return Response.json({ draft: drafts[0] });
      },
    });
    render(
      <Providers>
        <PendingDraftChip contactId="p1" />
      </Providers>,
    );

    expect(await screen.findByText('Utkast – ej skickat ännu')).toBeInTheDocument();
    expect(screen.getAllByRole('listitem')).toHaveLength(1);
    expect(fetch.mock.calls.some(([url]) => String(url).endsWith('?contact_id=p1'))).toBe(true);

    fireEvent.click(
      screen.getByRole('button', { name: 'Markera utkastet Sponsring 2027 som skickat' }),
    );
    await waitFor(() => expect(screen.queryByText('Utkast – ej skickat ännu')).toBeNull());
    expect(fetch).toHaveBeenCalledWith(
      `${BASE}/mail/drafts/d1/mark-sent`,
      expect.objectContaining({ method: 'POST' }),
    );
  });

  it('refreshes the open record page, its timeline and Följ upp idag', async () => {
    let drafts = [draft('d1', 'created')];
    mockApi({
      [`GET ${BASE}/mail/drafts`]: () => Response.json({ drafts }),
      [`POST ${BASE}/mail/drafts/d1/mark-sent`]: () => {
        drafts = [draft('d1', 'sent')];
        return Response.json({ draft: drafts[0] });
      },
    });
    // What the contact page shows: Kontaktad, the outreach on the timeline, the next
    // follow-up. None of it is under the lists' keys.
    const client = createQueryClient();
    const shown = [
      ['org', 'exempel', 'record', 'person', 'p1'],
      ['org', 'exempel', 'timeline', 'person', 'p1'],
      ['org', 'exempel', 'follow-ups', 'queue'],
      ['org', 'exempel', 'records', 'person'],
    ];
    for (const key of shown) client.setQueryData(key, {});
    render(
      <Providers client={client}>
        <PendingDraftChip contactId="p1" />
      </Providers>,
    );

    fireEvent.click(await screen.findByRole('button', { name: /som skickat/ }));
    await waitFor(() => expect(screen.queryByText('Utkast – ej skickat ännu')).toBeNull());
    for (const key of shown) {
      expect(client.getQueryState(key)?.isInvalidated, key.join('/')).toBe(true);
    }
  });

  it('shows nothing without waiting drafts, and no button to a read-only member', async () => {
    mockApi({
      [`GET ${BASE}/mail/drafts`]: () => Response.json({ drafts: [draft('d2', 'sent')] }),
    });
    const { container, unmount } = render(
      <Providers>
        <PendingDraftChip contactId="p1" />
      </Providers>,
    );
    await waitFor(() => expect(vi.mocked(globalThis.fetch)).toHaveBeenCalled());
    expect(container.querySelector('.pending-drafts')).toBeNull();
    expect(screen.queryByText('Utkast – ej skickat ännu')).toBeNull();
    unmount();

    mockApi({
      [`GET ${BASE}/mail/drafts`]: () => Response.json({ drafts: [draft('d1', 'created')] }),
    });
    render(
      <Providers permissions={['records.read']}>
        <PendingDraftChip contactId="p1" />
      </Providers>,
    );
    expect(await screen.findByText('Utkast – ej skickat ännu')).toBeInTheDocument();
    expect(screen.queryByRole('button')).toBeNull();
  });

  it('says so when marking failed', async () => {
    mockApi({
      [`GET ${BASE}/mail/drafts`]: () => Response.json({ drafts: [draft('d1', 'created')] }),
      [`POST ${BASE}/mail/drafts/d1/mark-sent`]: () =>
        Response.json({ error: { code: 'internal_error', request_id: 'r' } }, { status: 500 }),
    });
    render(
      <Providers>
        <PendingDraftChip contactId="p1" />
      </Providers>,
    );
    fireEvent.click(await screen.findByRole('button', { name: /som skickat/ }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Det gick inte att markera utkastet som skickat.',
    );
  });
});

describe('Har du skickat mejlet? in the compose dialog (#81)', () => {
  function api() {
    const marked: string[] = [];
    mockApi({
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
          default_open_method: 'eml',
        }),
      [`GET ${BASE}/email-templates`]: () => Response.json({ templates: [] }),
      [`POST ${BASE}/mail/drafts`]: (init) => {
        const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
        return Response.json(
          {
            draft_id: 'd9',
            status: 'created',
            open_method: body.open_method,
            eml_url: `${BASE}/mail/drafts/d9/eml`,
            mailto_url: 'mailto:asa.oberg@example.com?subject=Hej&body=Hej',
            mailto_reason: null,
            clipboard: {
              subject_line: 'Ämne: Hej',
              body: 'Hej Åsa',
              recipients: 'asa.oberg@example.com',
              cc: '',
            },
          },
          { status: 201 },
        );
      },
      [`POST ${BASE}/mail/drafts/d9/mark-sent`]: () => {
        marked.push('d9');
        return Response.json({ draft: draft('d9', 'sent') });
      },
    });
    return marked;
  }

  async function write() {
    fireEvent.change(await screen.findByLabelText('Ämne'), { target: { value: 'Hej' } });
    fireEvent.change(screen.getByLabelText('Meddelande'), { target: { value: 'Hej Åsa' } });
  }

  it('asks after an .eml download and marks the draft as sent', async () => {
    const marked = api();
    const onClose = vi.fn();
    render(
      <Providers>
        <ComposeDialog contactId="p1" onClose={onClose} />
      </Providers>,
    );
    await write();
    fireEvent.click(screen.getByRole('button', { name: 'Ladda ner som utkast (.eml)' }));

    expect(await screen.findByText('Har du skickat mejlet?')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Ja, markera som skickat' }));
    expect(
      await screen.findByText('Markerat som skickat. Kontakten är nu kontaktad.'),
    ).toBeInTheDocument();
    expect(marked).toEqual(['d9']);
    fireEvent.click(screen.getByRole('button', { name: 'Klar' }));
    expect(onClose).toHaveBeenCalledOnce();
  });

  it('Inte än closes without marking', async () => {
    const marked = api();
    const onClose = vi.fn();
    render(
      <Providers>
        <ComposeDialog contactId="p1" onClose={onClose} />
      </Providers>,
    );
    await write();
    fireEvent.click(screen.getByRole('button', { name: 'Andra sätt att öppna' }));
    fireEvent.click(
      await screen.findByRole('menuitem', { name: 'Öppna i e-postprogram (mailto)' }),
    );
    fireEvent.click(await screen.findByRole('button', { name: 'Inte än' }));
    expect(onClose).toHaveBeenCalledOnce();
    expect(marked).toEqual([]);
  });

  it('asks after copying too, and keeps the dialog open', async () => {
    const marked = api();
    vi.stubGlobal('navigator', {
      ...navigator,
      clipboard: { writeText: vi.fn().mockResolvedValue(undefined) },
    });
    render(
      <Providers>
        <ComposeDialog contactId="p1" onClose={vi.fn()} />
      </Providers>,
    );
    await write();
    fireEvent.click(screen.getByRole('button', { name: 'Andra sätt att öppna' }));
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Kopiera ämne och text' }));
    expect(await screen.findByText('Har du skickat mejlet?')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Inte än' }));
    await waitFor(() => expect(screen.queryByText('Har du skickat mejlet?')).toBeNull());
    expect(screen.getByLabelText('Meddelande')).toHaveValue('Hej Åsa');
    expect(marked).toEqual([]);
  });

  it('closes the dialog with Klar once a copied draft is marked as sent', async () => {
    const marked = api();
    const onClose = vi.fn();
    vi.stubGlobal('navigator', {
      ...navigator,
      clipboard: { writeText: vi.fn().mockResolvedValue(undefined) },
    });
    render(
      <Providers>
        <ComposeDialog contactId="p1" onClose={onClose} />
      </Providers>,
    );
    await write();
    fireEvent.click(screen.getByRole('button', { name: 'Andra sätt att öppna' }));
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Kopiera ämne och text' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Ja, markera som skickat' }));
    expect(
      await screen.findByText('Markerat som skickat. Kontakten är nu kontaktad.'),
    ).toBeInTheDocument();
    expect(marked).toEqual(['d9']);
    // Nothing is left to do here: the form with the same text would invite a second draft.
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Klar' }));
    expect(onClose).toHaveBeenCalledOnce();
  });
});

describe('A synced mailbox sees the send by itself (#81)', () => {
  function api(status: 'created' | 'sent') {
    const calls = { syncs: 0, marked: 0 };
    mockApi({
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
          mailbox: { state: 'linked', email_address: 'anna.berg@example.com', detects_sent: true },
          recent_drafts: [],
          default_open_method: 'eml',
        }),
      [`GET ${BASE}/email-templates`]: () => Response.json({ templates: [] }),
      [`POST ${BASE}/mail/drafts`]: () =>
        Response.json(
          {
            draft_id: 'd9',
            status: 'created',
            open_method: 'eml',
            eml_url: `${BASE}/mail/drafts/d9/eml`,
          },
          { status: 201 },
        ),
      [`GET ${BASE}/mail/drafts/d9`]: () =>
        Response.json({
          draft: {
            ...draft('d9', status),
            sent_at: status === 'sent' ? '2026-12-11T13:32:00Z' : null,
            match_method: status === 'sent' ? 'heuristic' : null,
          },
        }),
      [`POST ${BASE}/mail/account/sync`]: () => {
        calls.syncs += 1;
        return Response.json({ queued: true });
      },
      [`POST ${BASE}/mail/drafts/d9/mark-sent`]: () => {
        calls.marked += 1;
        return Response.json({
          draft: { ...draft('d9', 'sent'), match_method: 'manual' },
        });
      },
    });
    return calls;
  }

  async function prepare() {
    render(
      <Providers>
        <ComposeDialog contactId="p1" onClose={vi.fn()} />
      </Providers>,
    );
    fireEvent.change(await screen.findByLabelText('Ämne'), { target: { value: 'Hej' } });
    fireEvent.change(screen.getByLabelText('Meddelande'), { target: { value: 'Hej Åsa' } });
    fireEvent.click(screen.getByRole('button', { name: 'Ladda ner som utkast (.eml)' }));
  }

  it('waits instead of asking, and asks for a sync', async () => {
    const calls = api('created');
    await prepare();

    expect(await screen.findByText(/Väntar på att du trycker Skicka/)).toBeInTheDocument();
    expect(screen.queryByText('Har du skickat mejlet?')).toBeNull();
    await waitFor(() => expect(calls.syncs).toBe(1));
    expect(calls.marked).toBe(0);
  });

  it('says so when the email turned up in Skickat', async () => {
    api('sent');
    await prepare();

    expect(await screen.findByText(/syns i Skickat/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Klar' })).toBeInTheDocument();
  });

  it('still lets the member mark it by hand', async () => {
    const calls = api('created');
    await prepare();

    fireEvent.click(await screen.findByRole('button', { name: 'Markera som skickat' }));
    expect(
      await screen.findByText('Markerat som skickat. Kontakten är nu kontaktad.'),
    ).toBeInTheDocument();
    expect(calls.marked).toBe(1);
  });
});

describe('Räkna även e-post som skickats direkt från Outlook (#81)', () => {
  it('lets an admin turn the setting off', async () => {
    const saved: unknown[] = [];
    signedInMember('production', {
      [`GET ${BASE}/mail/account`]: () =>
        Response.json({ state: 'not_connected', linked_here: false, account: null }),
      [`GET ${BASE}/settings/sections/mail`]: () =>
        Response.json({ backfill_days: 90, count_direct_outlook_sends: true }),
      [`PATCH ${BASE}/settings/sections/mail`]: (init) => {
        const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
        saved.push(body);
        return Response.json({ backfill_days: 90, ...body });
      },
    });
    renderApp('/o/exempel/settings/email');

    const toggle = await screen.findByRole('checkbox', {
      name: 'Räkna även e-post som skickats direkt från Outlook (utan CRM-utkast)',
    });
    expect(toggle).toBeChecked();
    fireEvent.click(toggle);
    await waitFor(() => expect(saved).toEqual([{ count_direct_outlook_sends: false }]));
    await waitFor(() => expect(toggle).not.toBeChecked());
  });
});

describe('Räkna alla senare mejl från kontakten som svar (#82, #126)', () => {
  it('is on by default and lets an admin turn it off', async () => {
    const saved: unknown[] = [];
    signedInMember('production', {
      [`GET ${BASE}/mail/account`]: () =>
        Response.json({ state: 'not_connected', linked_here: false, account: null }),
      [`GET ${BASE}/settings/sections/mail`]: () =>
        Response.json({ backfill_days: 90, count_direct_outlook_sends: true }),
      [`PATCH ${BASE}/settings/sections/mail`]: (init) => {
        const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
        saved.push(body);
        return Response.json({ backfill_days: 90, count_direct_outlook_sends: true, ...body });
      },
    });
    renderApp('/o/exempel/settings/email');

    const toggle = await screen.findByRole('checkbox', {
      name: 'Räkna alla senare mejl från kontakten som svar, även utanför tråden',
    });
    expect(toggle).toBeChecked();
    fireEvent.click(toggle);
    await waitFor(() => expect(saved).toEqual([{ count_any_message_as_reply: false }]));
    await waitFor(() => expect(toggle).not.toBeChecked());
  });
});
