import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { renderApp, signedInMember } from '@/test/renderApp';

const PAIRS = '/api/o/exempel/duplicate-pairs';
const COUNTS = '/api/o/exempel/duplicate-pairs/counts';
const DISMISSALS = '/api/o/exempel/duplicate-pairs/dismissals';

function company(id: string, name: string, extra: Record<string, unknown> = {}) {
  return {
    id,
    name,
    org_number: null,
    domain: 'grossist.example',
    city: 'Malmö',
    owner_name: 'Anna Berg',
    created_at: '2026-11-02T10:00:00+00:00',
    deleted: false,
    ...extra,
  };
}

const PAIR = {
  a: company('c1', 'Exempel Grossisten AB'),
  b: company('c2', 'Exempel Grossisten i Malmö AB'),
  reasons: [{ kind: 'domain' }, { kind: 'name', score: 0.71 }],
  strength: 'strong',
};

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('DuplicatesPage', () => {
  it('lists pairs with their reasons and the count per tab', async () => {
    signedInMember('production', {
      [`GET ${COUNTS}`]: () => Response.json({ counts: { company: 1, person: 0 } }),
      [`GET ${PAIRS}`]: () => Response.json({ pairs: [PAIR], total: 1, next_cursor: null }),
    });

    renderApp('/o/exempel/dubbletter');

    const card = (await screen.findByText('Exempel Grossisten AB')).closest('li')!;
    expect(within(card).getByText('Samma domän')).toBeInTheDocument();
    expect(within(card).getByText('Liknande namn (71 %)')).toBeInTheDocument();
    expect(within(card).getByText('Exempel Grossisten i Malmö AB')).toBeInTheDocument();
    expect(within(card).getByRole('button', { name: 'Slå ihop' })).toBeInTheDocument();
    expect(await screen.findByRole('tab', { name: /Företag\s*1/ })).toBeInTheDocument();
    expect(document.title).toContain('Dubbletter');
  });

  it('"Inte dubbletter" dismisses the pair and offers Ångra', async () => {
    let dismissed = false;
    const dismiss = vi.fn(() => {
      dismissed = true;
      return Response.json({
        dismissal: {
          id: 'd1',
          entity_type: 'company',
          record_a_id: 'c1',
          record_b_id: 'c2',
          dismissed_at: '2026-12-08T10:00:00+00:00',
          revoked_at: null,
        },
      });
    });
    signedInMember('production', {
      [`GET ${COUNTS}`]: () => Response.json({ counts: { company: 1, person: 0 } }),
      [`GET ${PAIRS}`]: () =>
        Response.json({ pairs: dismissed ? [] : [PAIR], total: 0, next_cursor: null }),
      [`POST ${DISMISSALS}`]: dismiss,
    });

    renderApp('/o/exempel/dubbletter');

    fireEvent.click(await screen.findByRole('button', { name: 'Inte dubbletter' }));
    await waitFor(() => expect(dismiss).toHaveBeenCalled());
    expect(await screen.findByText('Inga troliga dubbletter just nu.')).toBeInTheDocument();
    expect(screen.getByText('Paret visas inte längre som dubbletter.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Ångra' })).toBeInTheDocument();
  });

  it('"Visa avfärdade" lists dismissed pairs', async () => {
    signedInMember('production', {
      [`GET ${COUNTS}`]: () => Response.json({ counts: { company: 0, person: 0 } }),
      [`GET ${PAIRS}`]: () => Response.json({ pairs: [], total: 0, next_cursor: null }),
      [`GET ${DISMISSALS}`]: () =>
        Response.json({
          dismissals: [
            {
              id: 'd1',
              entity_type: 'company',
              record_a_id: 'c1',
              record_b_id: 'c2',
              dismissed_at: '2026-12-01T10:00:00+00:00',
              dismissed_by_name: 'Sara Nordström',
              revoked_at: null,
              a: PAIR.a,
              b: PAIR.b,
            },
          ],
        }),
    });

    renderApp('/o/exempel/dubbletter');

    fireEvent.click(await screen.findByLabelText('Visa avfärdade'));
    expect(await screen.findByText('Markerad av Sara Nordström 2026-12-01')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Ångra' })).toBeInTheDocument();
  });
});
