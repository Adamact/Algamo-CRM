import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { MemoryRouter } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ToastProvider } from '@/components/toast/Toast';
import { createQueryClient } from '@/lib/queryClient';
import { OrgReactContext, type OrgContextValue } from '@/org/useOrg';
import { mockApi, TEST_ORG } from '@/test/renderApp';

import type { ComposeContext } from './api';
import { ComposeDialog } from './ComposeDialog';

const BASE = '/api/o/exempel';
const MAILTO = 'mailto:asa.oberg@example.com?subject=Hej&body=Hej';
type Json = Record<string, unknown>;

function context(detectsSent: boolean): ComposeContext {
  return {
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
    mailbox: {
      state: 'linked',
      email_address: 'saga.lund@example.com',
      detects_sent: detectsSent,
      provider: 'imap',
    },
    recent_drafts: [],
    default_open_method: 'outlook_web',
  };
}

function api(detectsSent: boolean) {
  const drafts: Json[] = [];
  mockApi({
    [`GET ${BASE}/mail/compose/p1`]: () => Response.json(context(detectsSent)),
    [`GET ${BASE}/email-templates`]: () => Response.json({ templates: [] }),
    [`POST ${BASE}/mail/drafts`]: (init) => {
      const body = JSON.parse(String(init?.body)) as Json;
      drafts.push(body);
      return Response.json(
        {
          draft_id: body.draft_id,
          status: 'created',
          status_reason: null,
          open_method: 'imap_draft',
          kind: 'server_draft_no_link',
          eml_url: `${BASE}/mail/drafts/${String(body.draft_id)}/eml`,
          mailto_url: MAILTO,
          mailto_reason: null,
        },
        { status: 201 },
      );
    },
    [`GET ${BASE}/mail/drafts/d1`]: () => Response.json({ draft: { id: 'd1', status: 'created' } }),
  });
  return drafts;
}

function Providers({ children }: { children: React.ReactNode }) {
  const [client] = useState(() => createQueryClient());
  return (
    <QueryClientProvider client={client}>
      <OrgReactContext.Provider value={TEST_ORG as unknown as OrgContextValue}>
        <ToastProvider>
          <MemoryRouter>{children}</MemoryRouter>
        </ToastProvider>
      </OrgReactContext.Provider>
    </QueryClientProvider>
  );
}

async function writeAndCreate() {
  render(
    <Providers>
      <ComposeDialog contactId="p1" onClose={vi.fn()} />
    </Providers>,
  );
  const subject = await screen.findByLabelText('Ämne');
  fireEvent.change(subject, { target: { value: 'Hej från föreningen' } });
  fireEvent.change(screen.getByLabelText('Meddelande'), { target: { value: 'Hej Åsa!' } });
  expect(
    screen.getByText(
      'Utkastet läggs i mappen Utkast i ditt e-postprogram. Du granskar och trycker Skicka själv.',
    ),
  ).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Skapa utkast i din e-post' }));
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('ComposeDialog with an IMAP mailbox (#126)', () => {
  it('says where the draft is, offers mailto instead, and opens no tab', async () => {
    const drafts = api(false);
    const open = vi.spyOn(window, 'open');
    await writeAndCreate();

    expect(
      await screen.findByText(
        'Utkastet ligger i mappen Utkast i ditt e-postprogram – öppna det där och tryck Skicka',
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Öppna som nytt mejl i stället' })).toHaveAttribute(
      'href',
      MAILTO,
    );
    expect(open).not.toHaveBeenCalled();
    expect(drafts[0]?.open_method).toBe('outlook_web');
    // Not polled yet: the member says whether it was sent.
    expect(screen.getByText('Har du skickat mejlet?')).toBeInTheDocument();
  });

  it('waits for the poll instead of asking once the mailbox has been synced', async () => {
    api(true);
    await writeAndCreate();

    await screen.findByText(
      'Utkastet ligger i mappen Utkast i ditt e-postprogram – öppna det där och tryck Skicka',
    );
    await waitFor(() => expect(screen.queryByText('Har du skickat mejlet?')).toBeNull());
  });
});
