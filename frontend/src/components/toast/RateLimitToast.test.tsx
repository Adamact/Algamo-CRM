import { act, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ToastProvider } from '@/components/toast/Toast';
import { api } from '@/lib/api';

afterEach(() => {
  vi.unstubAllGlobals();
});

function stubRateLimited() {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () =>
      Response.json(
        { error: { code: 'rate_limited', retry_after: 30 } },
        { status: 429, headers: { 'Retry-After': '30' } },
      ),
    ),
  );
}

describe('rate limit toast', () => {
  it('shows the Swedish toast once for a burst of 429 answers', async () => {
    stubRateLimited();
    render(
      <ToastProvider>
        <p>Sida</p>
      </ToastProvider>,
    );

    await act(async () => {
      await Promise.allSettled([api('/o/exempel/x'), api('/o/exempel/y'), api('/o/exempel/z')]);
    });

    expect(screen.getAllByText('För många förfrågningar. Försök igen om en stund.')).toHaveLength(
      1,
    );
  });

  it('does not show it for a locked sign-in (its own message)', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => Response.json({ error: { code: 'login_locked' } }, { status: 429 })),
    );
    render(
      <ToastProvider>
        <p>Sida</p>
      </ToastProvider>,
    );

    await act(async () => {
      await api('/auth/login').catch(() => undefined);
    });

    expect(screen.queryByText(/För många förfrågningar/)).not.toBeInTheDocument();
  });
});
