import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

const PREVIEW = '/api/o/exempel/handover/preview/u2';

function member(userId: string, name: string, extra: Record<string, unknown> = {}) {
  return {
    id: `m-${userId}`,
    user_id: userId,
    name,
    email: `${userId}@example.com`,
    title: null,
    role: 'member',
    status: 'active',
    joined_at: '2026-01-10T09:00:00+00:00',
    last_seen_at: null,
    previous_role: null,
    owned_records: 0,
    is_self: false,
    ...extra,
  };
}

const MEMBERS = {
  members: [
    member('u1', 'Anna Berg', { role: 'admin', is_self: true }),
    member('u2', 'Bertil Bok', { owned_records: 7 }),
    member('u9', 'Åsa Öberg'),
  ],
};

const PREVIEW_BODY = {
  from_user_id: 'u2',
  include_deleted: false,
  types: [
    {
      entity_type: 'company',
      label_key: 'entities.organization',
      count: 5,
      ids: ['c1', 'c2', 'c3', 'c4', 'c5'],
    },
    { entity_type: 'deal', label_key: 'entities.invitation', count: 2, ids: ['d1', 'd2'] },
    { entity_type: 'follow_up', label_key: 'entities.membership', count: 0, ids: [] },
  ],
};

function handlers(extra: Record<string, (init: RequestInit | undefined) => Response> = {}) {
  return {
    'GET /api/o/exempel/members?status=all': () => Response.json(MEMBERS),
    'GET /api/o/exempel/members/assignable': () =>
      Response.json({
        members: [{ id: 'u9', name: 'Åsa Öberg', email: 'u9@example.com', initials: 'ÅÖ' }],
      }),
    [`GET ${PREVIEW}`]: () => Response.json(PREVIEW_BODY),
    ...extra,
  };
}

async function pickReceiver() {
  fireEvent.click(await screen.findByRole('button', { name: /^Ändra Till:/ }));
  const input = screen.getByRole('combobox', { name: 'Till' });
  fireEvent.change(input, { target: { value: 'asa' } });
  // The assignable members load when the picker opens.
  fireEvent.click(await screen.findByRole('option', { name: /Åsa Öberg/ }));
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('HandoverWizard', () => {
  it('previews the counts, hands over the checked types with the note and reports', async () => {
    const fetch = signedInMember(
      'production',
      handlers({
        'POST /api/o/exempel/handover': () =>
          Response.json({ moved: 4, skipped: 1, counts: { company: 4 }, to_user_id: 'u9' }),
      }),
    );
    renderApp('/o/exempel/settings/members/u2/handover');

    expect(await screen.findByLabelText('Organisation: 5')).toBeChecked();
    expect(screen.getByLabelText('Inbjudan: 2')).toBeChecked();
    expect(screen.getByLabelText('Medlemskap: 0')).toBeDisabled();
    expect(screen.getByText('Bertil Bok')).toBeInTheDocument();

    await pickReceiver();
    fireEvent.click(screen.getByLabelText('Inbjudan: 2'));
    fireEvent.change(screen.getByLabelText('Överlämningsanteckning'), {
      target: { value: 'Sponsorn förväntar sig logga på bilen före juni.' },
    });
    expect(screen.getByText('5 poster går från Bertil Bok till Åsa Öberg.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Överlämna 5 poster' }));

    expect(await screen.findByText('4 poster har överlämnats till Åsa Öberg.')).toBeInTheDocument();
    expect(
      screen.getByText('1 post hoppades över eftersom den redan bytt ansvarig.'),
    ).toBeInTheDocument();
    const post = fetch.mock.calls.find(([, init]) => init?.method === 'POST')!;
    expect(JSON.parse(String((post[1] as RequestInit).body))).toEqual({
      from_user_id: 'u2',
      to_user_id: 'u9',
      records: { company: ['c1', 'c2', 'c3', 'c4', 'c5'] },
      include_deleted: false,
      note: 'Sponsorn förväntar sig logga på bilen före juni.',
    });
  });

  it('shows the empty state when the member owns nothing', async () => {
    signedInMember(
      'production',
      handlers({
        [`GET ${PREVIEW}`]: () =>
          Response.json({
            ...PREVIEW_BODY,
            types: PREVIEW_BODY.types.map((t) => ({ ...t, count: 0, ids: [] })),
          }),
      }),
    );
    renderApp('/o/exempel/settings/members/u2/handover');

    expect(
      await screen.findByText('Bertil Bok är inte ansvarig för några poster.'),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Överlämna 0 poster' })).toBeDisabled();
  });

  it('is not available to a member for someone else', async () => {
    signedInMember('production', {
      ...handlers(),
      'GET /api/o/exempel/context': () =>
        Response.json({
          ...TEST_ORG,
          membership: { role: 'member', title: null },
          permissions: TEST_ORG.permissions.filter((p) => p !== 'handover.any'),
        }),
    });
    renderApp('/o/exempel/settings/members/u2/handover');

    expect(await screen.findByText('Sidan hittades inte')).toBeInTheDocument();
  });

  it('is offered from the member row menu', async () => {
    signedInMember('production', {
      'GET /api/o/exempel/members?status=active': () => Response.json(MEMBERS),
      ...handlers(),
    });
    const { router } = renderApp('/o/exempel/settings/members');

    const row = (await screen.findByText('Bertil Bok')).closest('tr')!;
    fireEvent.click(within(row).getByRole('button', { name: 'Åtgärder för Bertil Bok' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Överlämna ansvar' }));

    await waitFor(() =>
      expect(router.state.location.pathname).toBe('/o/exempel/settings/members/u2/handover'),
    );
  });
});
