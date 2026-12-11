import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { SUBPROCESSOR_NOTICE_KEY, subprocessorChangeIsRecent } from '@/legal/documents';
import { noContent, renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

const BANNER = 'Listan över underbiträden har uppdaterats.';
const NOTICES = 'GET /api/me/notices';
const DISMISS = `POST /api/me/notices/${encodeURIComponent(SUBPROCESSOR_NOTICE_KEY)}/dismiss`;

function show(dismissed: string[], extra: Parameters<typeof signedInMember>[1] = {}) {
  const fetch = signedInMember('production', {
    [NOTICES]: () => Response.json({ dismissed }),
    ...extra,
  });
  renderApp('/o/exempel/trash');
  return fetch;
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  // Five days after the list's change date (docs/legal/underbitraden.md: 2026-12-10).
  vi.setSystemTime(new Date('2026-12-15T10:00:00+01:00'));
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('subprocessorChangeIsRecent', () => {
  it('is true from the change date and for 30 days', () => {
    expect(subprocessorChangeIsRecent(new Date(2026, 11, 9, 23, 59), '2026-12-10')).toBe(false);
    expect(subprocessorChangeIsRecent(new Date(2026, 11, 10, 0, 0), '2026-12-10')).toBe(true);
    expect(subprocessorChangeIsRecent(new Date(2027, 0, 8, 23, 59), '2026-12-10')).toBe(true);
    expect(subprocessorChangeIsRecent(new Date(2027, 0, 9, 0, 0), '2026-12-10')).toBe(false);
    expect(subprocessorChangeIsRecent(new Date(2026, 11, 15), null)).toBe(false);
  });
});

describe('SubprocessorChangeBanner', () => {
  it('shows org admins the change until they dismiss it', async () => {
    const dismiss = vi.fn(noContent);
    show([], { [DISMISS]: dismiss });

    expect(await screen.findByText(BANNER)).toBeVisible();
    expect(screen.getByRole('link', { name: 'Visa listan' })).toHaveAttribute(
      'href',
      '/underbitraden',
    );
    fireEvent.click(screen.getByRole('button', { name: 'Dölj' }));

    await waitFor(() => expect(dismiss).toHaveBeenCalled());
    expect(screen.queryByText(BANNER)).toBeNull();
  });

  it('stays hidden once this user dismissed it', async () => {
    const fetch = show([SUBPROCESSOR_NOTICE_KEY]);
    await waitFor(() => expect(fetch).toHaveBeenCalledWith('/api/me/notices', expect.anything()));
    expect(screen.queryByText(BANNER)).toBeNull();
  });

  it('is gone 30 days after the change', async () => {
    vi.setSystemTime(new Date('2027-01-10T10:00:00+01:00'));
    const fetch = show([]);
    await screen.findByRole('main');
    expect(screen.queryByText(BANNER)).toBeNull();
    expect(fetch).not.toHaveBeenCalledWith('/api/me/notices', expect.anything());
  });

  it('is not shown to members', async () => {
    const fetch = show([], {
      'GET /api/o/exempel/context': () =>
        Response.json({
          ...TEST_ORG,
          membership: { role: 'member', title: null },
          permissions: TEST_ORG.permissions.filter((p) => p !== 'org.settings.update'),
        }),
    });
    await screen.findByRole('main');
    expect(screen.queryByText(BANNER)).toBeNull();
    expect(fetch).not.toHaveBeenCalledWith('/api/me/notices', expect.anything());
  });
});
