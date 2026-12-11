import { fireEvent, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

const BACKUP = 'POST /api/o/exempel/export/backup';

let createObjectURL: ReturnType<typeof vi.fn>;

beforeEach(() => {
  createObjectURL = vi.fn(() => 'blob:zip');
  vi.stubGlobal('URL', Object.assign(URL, { createObjectURL, revokeObjectURL: vi.fn() }));
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('Inställningar → Data och export (#64)', () => {
  it('downloads the backup, and asks to wait when rate limited', async () => {
    let calls = 0;
    signedInMember('production', {
      [BACKUP]: () => {
        calls += 1;
        return calls === 1
          ? new Response(new Blob(['PK']), {
              headers: {
                'Content-Disposition': 'attachment; filename="exempel_backup_2026-12-08.zip"',
              },
            })
          : Response.json({ error: { code: 'rate_limited' } }, { status: 429 });
      },
    });
    renderApp('/o/exempel/settings/data-export');

    expect(
      await screen.findByText(/Du får en zip-fil med en CSV-fil per tabell/),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Skapa export' }));
    expect(
      await screen.findByText('exempel_backup_2026-12-08.zip har laddats ner.'),
    ).toBeInTheDocument();
    expect(createObjectURL).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole('button', { name: 'Skapa export' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Vänta några minuter innan du skapar en ny export.',
    );
  });

  it('is not listed for a member', async () => {
    signedInMember('production', {
      'GET /api/o/exempel/context': () =>
        Response.json({
          ...TEST_ORG,
          membership: { role: 'member', title: null },
          permissions: TEST_ORG.permissions.filter(
            (p) => p !== 'records.export' && p !== 'org.settings.update',
          ),
        }),
    });
    renderApp('/o/exempel/settings');
    expect(await screen.findByRole('link', { name: 'Allmänt' })).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Data och export' })).toBeNull();
  });
});
