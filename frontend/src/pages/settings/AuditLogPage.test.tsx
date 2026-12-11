import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { AuditItem } from '@/api/auditLog';
import { renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

const BASE = '/api/o/exempel/audit-log';
const MEMBERS = 'GET /api/o/exempel/members?status=all';

const anna = { type: 'user', user_id: 'u1', name: 'Anna Berg', inactive: false, unknown: false };

function item(id: string, extra: Partial<AuditItem> = {}): AuditItem {
  return {
    kind: 'audit',
    id,
    occurred_at: '2026-11-29T23:30:05+00:00',
    actor: anna as AuditItem['actor'],
    action: 'member.invited',
    target: null,
    outcome: 'success',
    metadata: {},
    ...extra,
  };
}

const ITEMS: AuditItem[] = [
  item('a1', {
    action: 'member.role_changed',
    metadata: { from_role: 'member', to_role: 'admin' },
    target: {
      type: 'membership',
      id: 'm1',
      label_key: 'entities.membership',
      name: 'Åsa Öberg',
      state: 'exists',
      href: '/o/exempel/settings/members',
    },
  }),
  item('a2', {
    action: 'http.request',
    outcome: 'denied',
    actor: { ...anna, name: 'Bertil Bok', inactive: true } as AuditItem['actor'],
    request: { method: 'PATCH', route: '/api/o/{org_slug}/members/{member_id}', status_code: 403 },
  }),
  item('a3', {
    action: 'org.settings_updated',
    actor: { type: 'system', user_id: null, name: null, inactive: false, unknown: false },
  }),
  item('r1', {
    kind: 'record',
    action: 'deleted',
    actor: { ...anna, name: null, unknown: true } as AuditItem['actor'],
    target: {
      type: 'organization',
      id: 'o1',
      label_key: 'entities.organization',
      name: 'Exempel Förening',
      state: 'deleted',
      href: null,
    },
    fields: [],
  }),
];

const page =
  (items: AuditItem[], next: string | null = null) =>
  () =>
    Response.json({ items, next_cursor: next });
const members = () =>
  Response.json({
    members: [{ id: 'm1', user_id: 'u9', name: 'Åsa Öberg', role: 'member', status: 'active' }],
  });

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('AuditLogPage', () => {
  it('shows time, user, event, object and details in the org time zone', async () => {
    signedInMember('production', { [`GET ${BASE}`]: page(ITEMS), [MEMBERS]: members });
    renderApp('/o/exempel/settings/audit-log');

    const table = await screen.findByRole('table');
    const row = within(table).getByText('Ändrade roll').closest('tr')!;
    // 23:30:05 UTC is 00:30:05 the next day in Stockholm.
    expect(within(row).getByText('2026-11-30 00:30:05')).toBeInTheDocument();
    expect(within(row).getByText('Anna Berg')).toBeInTheDocument();
    expect(within(row).getByRole('link', { name: 'Åsa Öberg' })).toHaveAttribute(
      'href',
      '/o/exempel/settings/members',
    );
    fireEvent.click(within(row).getByRole('button', { name: 'Visa detaljer' }));
    expect(within(row).getByText('Medlem')).toBeInTheDocument();
    expect(within(row).getByText('Administratör')).toBeInTheDocument();

    const request = within(table)
      .getByText(/Ändringsanrop/)
      .closest('tr')!;
    expect(within(request).getByText('Nekad')).toBeInTheDocument();
    expect(within(request).getByText('Bertil Bok (inaktiv)')).toBeInTheDocument();
    expect(within(table).getByText('System')).toBeInTheDocument();

    const record = within(table)
      .getByText(/Flyttade organisation Exempel Förening/)
      .closest('tr')!;
    expect(within(record).getByText('Tidigare medlem')).toBeInTheDocument();
    expect(within(record).getByText('Exempel Förening (i papperskorgen)')).toBeInTheDocument();
    expect(screen.getByText('Loggen kan inte ändras eller raderas.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Granskningslogg' })).toHaveAttribute(
      'aria-current',
      'page',
    );
  });

  it('names a public API key as the actor of its requests (#136)', async () => {
    signedInMember('production', {
      [`GET ${BASE}`]: page([
        item('k1', {
          action: 'http.request',
          actor: {
            type: 'integration',
            user_id: null,
            name: 'Attestro-synk',
            inactive: false,
            unknown: false,
          },
          request: { method: 'PATCH', route: '/api/v1/companies/{record_id}', status_code: 200 },
          metadata: {
            path_ids: { record_id: 'c1' },
            api_key: {
              id: 'k1',
              prefix: 'Ab12Cd34',
              name: 'Attestro-synk',
              created_by_user_id: 'u1',
            },
          },
        }),
      ]),
      [MEMBERS]: members,
    });
    renderApp('/o/exempel/settings/audit-log');

    const table = await screen.findByRole('table');
    const row = within(table).getByText('API: Attestro-synk').closest('tr')!;
    fireEvent.click(within(row).getByRole('button', { name: 'Visa detaljer' }));
    expect(within(row).getByText('Attestro-synk (Ab12Cd34)')).toBeInTheDocument();
    expect(within(row).queryByText(/created_by_user_id/)).not.toBeInTheDocument();
  });

  it('restores the filter from the URL and sends it with every page', async () => {
    const fetch = signedInMember('production', {
      [`GET ${BASE}?actor=u9&actions=member.invited&include_record_events=true`]: page(
        [item('a1')],
        'c1',
      ),
      [`GET ${BASE}?actor=u9&actions=member.invited&include_record_events=true&cursor=c1`]: page([
        item('a2', { action: 'member.invited', occurred_at: '2026-11-28T10:00:00+00:00' }),
      ]),
      [MEMBERS]: members,
    });
    renderApp('/o/exempel/settings/audit-log?actor=u9&actions=member.invited&records=1');

    await screen.findByRole('table');
    expect(screen.getByLabelText('Visa även poständringar')).toBeChecked();
    expect(screen.getByText('1 händelsetyp')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Visa fler' }));
    await waitFor(() =>
      expect(within(screen.getByRole('table')).getAllByText('Bjöd in medlem')).toHaveLength(2),
    );
    expect(fetch).toHaveBeenCalledWith(
      `${BASE}?actor=u9&actions=member.invited&include_record_events=true&cursor=c1`,
      expect.anything(),
    );
  });

  it('toggles change requests and shows the empty state', async () => {
    const fetch = signedInMember('production', {
      [`GET ${BASE}`]: page([item('a1')]),
      [`GET ${BASE}?include_requests=true`]: page([]),
      [MEMBERS]: members,
    });
    renderApp('/o/exempel/settings/audit-log');
    await screen.findByRole('table');

    fireEvent.click(screen.getByLabelText('Visa även ändringsanrop'));

    expect(await screen.findByText('Inga händelser matchar filtret.')).toBeInTheDocument();
    expect(fetch).toHaveBeenCalledWith(`${BASE}?include_requests=true`, expect.anything());
  });

  it('exports the filtered rows as CSV and says when the export was capped', async () => {
    const createObjectURL = vi.fn(() => 'blob:csv');
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL, revokeObjectURL: vi.fn() }));
    const fetch = signedInMember('production', {
      [`GET ${BASE}?from=2026-11-01`]: page([item('a1')]),
      [MEMBERS]: members,
      [`POST ${BASE}/export.csv`]: () =>
        new Response('﻿occurred_at\r\n', {
          headers: {
            'Content-Type': 'text/csv',
            'Content-Disposition': 'attachment; filename="granskningslogg-exempel.csv"',
            'X-CRM-Export-Rows': '20000',
            'X-CRM-Export-Truncated': 'true',
          },
        }),
    });
    renderApp('/o/exempel/settings/audit-log?from=2026-11-01');
    await screen.findByRole('table');

    fireEvent.click(screen.getByRole('button', { name: 'Exportera CSV' }));

    expect(
      await screen.findByText(
        'Exporten innehåller de 20000 senaste händelserna. Begränsa filtret för att få med resten.',
      ),
    ).toBeInTheDocument();
    const call = fetch.mock.calls.find(([url]) => String(url).endsWith('/export.csv'))!;
    const init = call[1] as RequestInit;
    expect(new Headers(init.headers).get('X-CRM-Request')).toBe('1');
    expect(JSON.parse(String(init.body))).toMatchObject({ from: '2026-11-01', actions: [] });
    expect(createObjectURL).toHaveBeenCalled();
  });

  it('is hidden from members without audit.read', async () => {
    signedInMember('production', {
      'GET /api/o/exempel/context': () =>
        Response.json({
          ...TEST_ORG,
          membership: { role: 'member', title: null },
          permissions: TEST_ORG.permissions.filter((p) => p !== 'audit.read'),
        }),
    });
    renderApp('/o/exempel/settings/audit-log');

    expect(await screen.findByText('Sidan hittades inte')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Granskningslogg' })).not.toBeInTheDocument();
  });
});
