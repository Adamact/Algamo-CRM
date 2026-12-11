import { screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { renderApp, mockApi } from '@/test/renderApp';

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('SubprocessorsPage', () => {
  it('shows the list signed out without any API call', async () => {
    const fetch = mockApi({});
    renderApp('/underbitraden');

    expect(
      await screen.findByRole('heading', { name: 'Underbiträden för Älgamo CRM' }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole('cell', { name: /^Hetzner Online GmbH, Tyskland/ }),
    ).toBeInTheDocument();
    expect(screen.getByText(/^Version 1\.0, senast ändrad 2026-12-10\.$/)).toBeInTheDocument();
    expect(document.title).toMatch(/Underbiträden för Älgamo CRM/);
    expect(fetch).not.toHaveBeenCalled();
  });
});
