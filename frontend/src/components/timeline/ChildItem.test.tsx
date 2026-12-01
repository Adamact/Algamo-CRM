import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { EntityMeta } from '@/api/meta';
import type { TimelineItemData } from '@/api/timeline';
import { RecordTimeline } from '@/components/timeline/RecordTimeline';
import { createQueryClient } from '@/lib/queryClient';
import { errorMessage } from '@/lib/errors';
import { type OrgContextValue, OrgReactContext } from '@/org/useOrg';
import { mockApi, TEST_ORG } from '@/test/renderApp';

const NOW = new Date('2026-11-30T15:00:00Z');
const URL = '/api/o/exempel/timeline/company/c1?limit=50';
const anna = {
  type: 'user',
  user_id: 'u-anna',
  name: 'Anna Berg',
  inactive: false,
  unknown: false,
};

const COMPANY: EntityMeta = {
  entity_type: 'company',
  singular_key: 'entities.tag.singular',
  definite_key: 'entities.tag.definite',
  href_template: '/o/{org_slug}/foretag/{id}',
  ownable: null,
  fields: {
    status: {
      type: 'select',
      label_key: 'fields.tag.name.label',
      options: null,
      org_options: { object_type: 'company', field_key: 'status' },
      option_labels: { lead: 'Het lead' },
    },
  },
};

function child(id: string, at: string, key: string, params: Record<string, string>) {
  return {
    kind: 'child',
    id,
    occurred_at: at,
    actor: anna,
    source: 'ui',
    payload: {
      child_entity_type: 'company_tag',
      child_id: 'l1',
      action: 'created',
      message_key: key,
      params,
    },
  } as unknown as TimelineItemData;
}

function renderTimeline(items: TimelineItemData[]) {
  mockApi({
    'GET /api/o/exempel/meta/entities': () => Response.json({ entities: [COMPANY] }),
    [`GET ${URL}`]: () => Response.json({ items, next_cursor: null, users: {} }),
  });
  render(
    <QueryClientProvider client={createQueryClient()}>
      <OrgReactContext.Provider value={TEST_ORG as unknown as OrgContextValue}>
        <RecordTimeline entityType="company" entityId="c1" now={NOW} />
      </OrgReactContext.Provider>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('child events and org options on the timeline (#35)', () => {
  it('renders child events with the actor and params', async () => {
    renderTimeline([
      child('e2', '2026-11-30T12:00:00Z', 'kunder.child.tagRemoved', { tag: 'Grossist' }),
      child('e1', '2026-11-30T11:00:00Z', 'kunder.child.tagAdded', { tag: 'Grossist' }),
      child('e0', '2026-11-30T10:00:00Z', 'kunder.child.fromTheFuture', {}),
    ]);

    expect(await screen.findByText(/Anna Berg tog bort taggen Grossist/)).toBeInTheDocument();
    expect(screen.getByText(/Anna Berg lade till taggen Grossist/)).toBeInTheDocument();
    expect(screen.getByText(/Anna Berg ändrade en kopplad post/)).toBeInTheDocument();
  });

  it("shows an org option's current label and a removed option's stored value", async () => {
    renderTimeline([
      {
        kind: 'history',
        id: 'h1',
        occurred_at: '2026-11-30T12:00:00Z',
        actor: anna,
        source: 'ui',
        payload: {
          action: 'updated',
          entity_type: 'company',
          event_count: 1,
          changes: [{ field: 'status', old: 'gammal', new: 'lead' }],
        },
      } as unknown as TimelineItemData,
    ]);

    fireEvent.click(await screen.findByRole('button', { name: 'Visa ändringar' }));

    expect(screen.getByText(/Het lead/)).toBeInTheDocument();
    expect(screen.getByText(/gammal/)).toBeInTheDocument();
  });
});

describe('record_conflict', () => {
  it('names who changed the field', () => {
    expect(errorMessage({ code: 'record_conflict', details: { changed_by: 'Erik Lund' } })).toBe(
      'Posten har ändrats av Erik Lund. Ladda om för att se de senaste ändringarna.',
    );
    expect(errorMessage({ code: 'record_conflict', details: {} })).toBe(
      'Posten har ändrats av någon annan. Ladda om för att se de senaste ändringarna.',
    );
  });
});
