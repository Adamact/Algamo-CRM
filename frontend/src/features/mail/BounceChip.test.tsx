import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { headerActionsFor } from '@/features/record-page/recordTabs';
import { createQueryClient } from '@/lib/queryClient';
import { OrgReactContext, type OrgContextValue } from '@/org/useOrg';
import { mockApi, TEST_ORG } from '@/test/renderApp';

import { BounceChip } from './BounceChip';
import './compose/register';

const PATH = 'GET /api/o/exempel/people/p1/outreach';

function summary(bounced: boolean) {
  return {
    last_contacted_at: '2026-12-01T10:00:00Z',
    last_reply_at: null,
    last_bounce_at: bounced ? '2026-12-01T10:05:00Z' : null,
    last_auto_reply_at: null,
    bounced,
  };
}

function renderChip() {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <OrgReactContext.Provider value={TEST_ORG as unknown as OrgContextValue}>
        <BounceChip contactId="p1" />
      </OrgReactContext.Provider>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('BounceChip (#82)', () => {
  it('says that the address bounced', async () => {
    mockApi({ [PATH]: () => Response.json(summary(true)) });
    renderChip();
    expect(await screen.findByText('E-postadressen studsade')).toBeInTheDocument();
  });

  it('shows nothing when the latest email was delivered', async () => {
    const fetch = mockApi({ [PATH]: () => Response.json(summary(false)) });
    const { container } = renderChip();
    await waitFor(() => expect(fetch).toHaveBeenCalled());
    await waitFor(() => expect(container.textContent).toBe(''));
  });

  it('is part of the contact page header only', () => {
    expect(headerActionsFor('person').some((action) => action.id === 'bounce-chip')).toBe(true);
    expect(headerActionsFor('company').some((action) => action.id === 'bounce-chip')).toBe(false);
  });
});
