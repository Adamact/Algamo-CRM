import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { createQueryClient } from '@/lib/queryClient';
import { OrgReactContext, type OrgContextValue } from '@/org/useOrg';
import { mockApi, TEST_ORG } from '@/test/renderApp';

import { EmailBackfillButton } from './EmailBackfillButton';

const PATH = '/api/o/exempel/people/p1/email-backfill';

function renderButton(org: object = TEST_ORG) {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <OrgReactContext.Provider value={org as unknown as OrgContextValue}>
        <EmailBackfillButton personId="p1" />
      </OrgReactContext.Provider>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('EmailBackfillButton (#79)', () => {
  it('starts a backfill and shows that it is running', async () => {
    const fetch = mockApi({
      [`GET ${PATH}`]: () => Response.json({ status: 'idle', found: 0 }),
      [`POST ${PATH}`]: () => Response.json({ status: 'queued' }),
    });
    renderButton();

    fireEvent.click(await screen.findByRole('button', { name: 'Hämta e-posthistorik' }));
    expect(await screen.findByText('Hämtar e-posthistorik…')).toBeInTheDocument();
    expect(fetch).toHaveBeenCalledWith(PATH, expect.objectContaining({ method: 'POST' }));
  });

  it('shows how many messages were found', async () => {
    mockApi({ [`GET ${PATH}`]: () => Response.json({ status: 'done', found: 3 }) });
    renderButton();
    expect(await screen.findByText('3 meddelanden hittades')).toBeInTheDocument();
  });

  it('is not offered in a support session, which never searches mailboxes (#33)', () => {
    const fetch = mockApi({});
    renderButton({
      ...TEST_ORG,
      support: { level: 'read_write', expires_at: '2026-12-12T18:00:00Z' },
    });
    expect(screen.queryByRole('button', { name: 'Hämta e-posthistorik' })).toBeNull();
    expect(fetch).not.toHaveBeenCalled();
  });

  it('explains when the worker queue is down', async () => {
    mockApi({
      [`GET ${PATH}`]: () => Response.json({ status: 'idle', found: 0 }),
      [`POST ${PATH}`]: () =>
        Response.json({ error: { code: 'queue_unavailable', request_id: 'r' } }, { status: 503 }),
    });
    renderButton();
    fireEvent.click(await screen.findByRole('button', { name: 'Hämta e-posthistorik' }));
    expect(
      await screen.findByText(
        'Det går inte att hämta e-posthistorik just nu. Försök igen om en stund.',
      ),
    ).toBeInTheDocument();
  });
});
