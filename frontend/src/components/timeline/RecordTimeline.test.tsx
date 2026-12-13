import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { EntityMeta } from '@/api/meta';
import type { TimelineItemData, TimelinePage } from '@/api/timeline';
import { RecordTimeline } from '@/components/timeline/RecordTimeline';
import { registerTimelineRenderer } from '@/components/timeline/renderers';
import { summaryChanges, TimelineRow } from '@/components/timeline/TimelineItem';
import { createQueryClient } from '@/lib/queryClient';
import { type OrgContextValue, OrgReactContext } from '@/org/useOrg';
import { expectNoA11yViolations } from '@/test/a11y';
import { mockApi, TEST_ORG } from '@/test/renderApp';

const NOW = new Date('2026-11-30T15:00:00Z');
const URL = '/api/o/exempel/timeline/deal/d1?limit=50';
const ANNA = 'u-anna';
const BO = 'u-bo';

const DEAL: EntityMeta = {
  entity_type: 'deal',
  singular_key: 'entities.organization.singular',
  definite_key: 'entities.organization.definite',
  href_template: '/o/{org_slug}/deals/{id}',
  ownable: 'owner_user_id',
  fields: {
    stage: {
      type: 'select',
      label_key: 'fields.membership.role.label',
      options: { owner: 'fields.membership.role.owner', member: 'fields.membership.role.member' },
    },
    amount: { type: 'money', label_key: 'fields.organization.currency.label', options: null },
    owner_user_id: { type: 'user', label_key: 'fields.membership.user.label', options: null },
    close_date: { type: 'date', label_key: 'fields.membership.joined_at.label', options: null },
    won: { type: 'boolean', label_key: 'fields.organization.archived_at.label', options: null },
    notes: { type: 'longtext', label_key: 'fields.membership.title.label', options: null },
    settings: { type: 'json', label_key: 'fields.organization.settings.label', options: null },
    stage_changed_at: {
      type: 'date',
      label_key: 'fields.deal.stage_changed_at.label',
      options: null,
    },
    closed_at: { type: 'date', label_key: 'fields.deal.closed_at.label', options: null },
  },
};

const anna = { type: 'user', user_id: ANNA, name: 'Anna Berg', inactive: false, unknown: false };

function item(
  id: string,
  occurredAt: string,
  payload: Record<string, unknown>,
  extra: Partial<TimelineItemData> = {},
): TimelineItemData {
  return {
    kind: 'history',
    id,
    occurred_at: occurredAt,
    actor: anna as TimelineItemData['actor'],
    source: 'ui',
    payload: { entity_type: 'deal', changes: [], event_count: 1, ...payload },
    ...extra,
  };
}

function page(items: TimelineItemData[], nextCursor: string | null = null): TimelinePage {
  return {
    items,
    next_cursor: nextCursor,
    users: {
      [ANNA]: { name: 'Anna Berg', inactive: false, unknown: false },
      [BO]: { name: 'Bo Ek', inactive: true, unknown: false },
    },
  };
}

function renderTimeline(pages: Record<string, TimelinePage>) {
  const fetchMock = mockApi({
    'GET /api/o/exempel/meta/entities': () => Response.json({ entities: [DEAL] }),
    ...Object.fromEntries(
      Object.entries(pages).map(([url, body]) => [`GET ${url}`, () => Response.json(body)]),
    ),
  });
  const result = render(
    <QueryClientProvider client={createQueryClient()}>
      <OrgReactContext.Provider value={TEST_ORG as unknown as OrgContextValue}>
        <RecordTimeline entityType="deal" entityId="d1" now={NOW} />
      </OrgReactContext.Provider>
    </QueryClientProvider>,
  );
  return { ...result, fetchMock };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('RecordTimeline', () => {
  it('shows sentences, month headers, relative times with absolute tooltips', async () => {
    const { container } = renderTimeline({
      [URL]: page([
        item('i3', '2026-11-30T12:00:00Z', {
          action: 'updated',
          changes: [
            { field: 'stage', old: 'member', new: 'owner' },
            { field: 'amount', old: null, new: 12500 },
          ],
        }),
        item('i2', '2026-11-30T11:00:00Z', { action: 'restored' }),
        item('i1', '2026-10-02T09:00:00Z', { action: 'created' }),
      ]),
    });

    expect(await screen.findByText(/Anna Berg ändrade Roll och Valuta/)).toBeInTheDocument();
    expect(screen.getByText(/Anna Berg återställde organisationen/)).toBeInTheDocument();
    expect(screen.getByText(/Anna Berg skapade organisationen/)).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'november 2026' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'oktober 2026' })).toBeInTheDocument();
    const time = screen.getByText('för 3 timmar sedan');
    expect(time).toHaveAttribute('title', '2026-11-30 13:00');
    await expectNoA11yViolations(container);
  });

  it('expands an update to type-aware old → new values', async () => {
    renderTimeline({
      [URL]: page([
        item('i1', '2026-11-30T12:00:00Z', {
          action: 'updated',
          changes: [
            { field: 'stage', old: 'member', new: 'owner' },
            { field: 'amount', old: null, new: 12500 },
            { field: 'owner_user_id', old: BO, new: ANNA },
            { field: 'close_date', old: '2026-12-01', new: '2027-01-15' },
            { field: 'won', old: false, new: true },
            { field: 'settings.followUp', old: { redacted: true }, new: { truncated: true } },
          ],
        }),
      ]),
    });

    expect(
      await screen.findByText(/Anna Berg ändrade Roll, Valuta, Användare och 3 fält till/),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Visa ändringar' }));
    const changes = screen.getAllByRole('listitem').slice(1);
    const text = changes.map((li) => li.textContent?.replace(/\s+/g, ' ').trim());

    expect(text).toEqual([
      'Roll: Medlem →ändrades till Ägare',
      'Valuta: (tomt) →ändrades till 12 500 kr',
      'Användare: Bo Ek (inaktiv) →ändrades till Anna Berg',
      'Gick med: 2026-12-01 →ändrades till 2027-01-15',
      'Arkiverad: Nej →ändrades till Ja',
      'Inställningar: followUp: [Raderat enligt GDPR] →ändrades till (för stort för att visas)',
    ]);
    expect(screen.getByRole('button', { name: 'Dölj ändringar' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
  });

  it('shortens long texts and shows a removed select option as stored', async () => {
    const long = 'x'.repeat(250);
    renderTimeline({
      [URL]: page([
        item('i1', '2026-11-30T12:00:00Z', {
          action: 'updated',
          changes: [
            { field: 'notes', old: null, new: long },
            { field: 'stage', old: 'gone_option', new: 'member' },
          ],
        }),
      ]),
    });
    fireEvent.click(await screen.findByRole('button', { name: 'Visa ändringar' }));

    expect(screen.getByText(/Roll:/).parentElement).toHaveTextContent('gone_option');
    expect(screen.getByText(`${'x'.repeat(200)}…`, { exact: false })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Visa allt' }));
    expect(screen.getByText(long, { exact: false })).toBeInTheDocument();
  });

  it('leaves derived timestamps out of the summary but lists them in the changes', async () => {
    renderTimeline({
      [URL]: page([
        item('i2', '2026-11-30T12:00:00Z', {
          action: 'updated',
          changes: [
            { field: 'stage', old: 'member', new: 'owner' },
            { field: 'stage_changed_at', old: '2026-11-01T08:00:00Z', new: '2026-11-30T12:00:00Z' },
            { field: 'closed_at', old: null, new: '2026-11-30T12:00:00Z' },
          ],
        }),
        item('i1', '2026-11-30T11:00:00Z', {
          action: 'updated',
          changes: [
            { field: 'stage_changed_at', old: '2026-10-01T08:00:00Z', new: '2026-11-01T08:00:00Z' },
          ],
        }),
      ]),
    });

    const list = await screen.findByRole('list');
    const sentences = within(list)
      .getAllByRole('listitem')
      .map((li) => li.querySelector('p')?.firstChild?.textContent);
    expect(sentences).toEqual(['Anna Berg ändrade Roll', 'Anna Berg ändrade Steg ändrat']);

    // "Visa ändringar" still lists every field, derived ones included (R4).
    fireEvent.click(screen.getAllByRole('button', { name: 'Visa ändringar' })[0]!);
    const toggle = screen.getByRole('button', { name: 'Dölj ändringar' });
    const changes = document.getElementById(toggle.getAttribute('aria-controls')!)!;
    const fields = within(changes)
      .getAllByRole('listitem')
      .map((li) => li.querySelector('.timeline__field')?.textContent);
    expect(fields).toEqual(['Roll:', 'Steg ändrat:', 'Avslutad:']);
  });

  it('keeps the derived timestamps of every entity type out of a summary with other changes', () => {
    const at = { old: null, new: '2026-11-30T12:00:00Z' };
    const status = { field: 'outreach_status', old: 'new', new: 'contacted' };
    expect(
      summaryChanges('person', [status, { field: 'outreach_status_changed_at', ...at }]),
    ).toEqual([status]);
    const draftStatus = { field: 'status', old: 'draft', new: 'sent' };
    expect(
      summaryChanges('email_draft', [draftStatus, { field: 'status_changed_at', ...at }]),
    ).toEqual([draftStatus]);
    // Only for the entity it belongs to: a company has no derived `closed_at`.
    const closed = { field: 'closed_at', ...at };
    expect(summaryChanges('company', [status, closed])).toEqual([status, closed]);
  });

  it('names system, inactive, former and import actors as specified', async () => {
    renderTimeline({
      [URL]: page([
        item(
          'i4',
          '2026-11-30T12:00:00Z',
          { action: 'deleted' },
          { actor: { type: 'system', user_id: null, name: null, inactive: false, unknown: false } },
        ),
        item(
          'i3',
          '2026-11-30T11:00:00Z',
          { action: 'restored' },
          { actor: { type: 'user', user_id: BO, name: 'Bo Ek', inactive: true, unknown: false } },
        ),
        item(
          'i2',
          '2026-11-30T10:00:00Z',
          { action: 'deleted' },
          { actor: { type: 'user', user_id: 'x', name: null, inactive: true, unknown: true } },
        ),
        item(
          'i1',
          '2026-11-30T09:00:00Z',
          { action: 'updated', changes: [{ field: 'amount', old: 1, new: 2 }] },
          { source: 'import' },
        ),
        item(
          'i0',
          '2026-11-30T08:00:00Z',
          {
            action: 'updated',
            source_detail: { file_name: 'kunder-2026.xlsx', sheet_name: 'Blad1', row_number: 4 },
            changes: [{ field: 'amount', old: 2, new: 3 }],
          },
          { source: 'import' },
        ),
        item(
          'u0',
          '2026-11-30T07:00:00Z',
          { action: 'deleted', source_detail: { file_name: 'kunder-2026.xlsx' } },
          { source: 'import_undo' },
        ),
      ]),
    });

    expect(
      await screen.findByText(/System flyttade organisationen till papperskorgen/),
    ).toBeInTheDocument();
    expect(screen.getByText(/Bo Ek \(inaktiv\) återställde organisationen/)).toBeInTheDocument();
    expect(
      screen.getByText(/Tidigare medlem flyttade organisationen till papperskorgen/),
    ).toBeInTheDocument();
    expect(screen.getByText(/^Import ändrade Valuta/)).toBeInTheDocument();
    expect(screen.getByText(/^Import \(kunder-2026\.xlsx\) ändrade Valuta/)).toBeInTheDocument();
    expect(screen.getByText(/ångrade importen från kunder-2026\.xlsx/)).toBeInTheDocument();
  });

  it('describes a handover of the owner field', async () => {
    renderTimeline({
      [URL]: page([
        item(
          'i1',
          '2026-11-30T12:00:00Z',
          { action: 'updated', changes: [{ field: 'owner_user_id', old: BO, new: ANNA }] },
          { source: 'handover' },
        ),
      ]),
    });

    expect(
      await screen.findByText(
        /Anna Berg överlämnade ansvaret från Bo Ek \(inaktiv\) till Anna Berg/,
      ),
    ).toBeInTheDocument();
  });

  it('loads the next page with "Visa fler" without duplicates', async () => {
    const { fetchMock } = renderTimeline({
      [URL]: page([item('i2', '2026-11-30T12:00:00Z', { action: 'restored' })], 'c1'),
      [`${URL}&cursor=c1`]: page([item('i1', '2026-11-30T11:00:00Z', { action: 'deleted' })]),
    });

    fireEvent.click(await screen.findByRole('button', { name: 'Visa fler' }));

    expect(
      await screen.findByText(/flyttade organisationen till papperskorgen/),
    ).toBeInTheDocument();
    expect(screen.getAllByText(/återställde/)).toHaveLength(1);
    expect(screen.queryByRole('button', { name: 'Visa fler' })).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.map(([url]) => url)).toContain(`${URL}&cursor=c1`);
  });

  it('renders a registered item kind with its own renderer, interleaved', async () => {
    const unregister = registerTimelineRenderer('note', ({ item, context }) => (
      <TimelineRow
        item={item}
        context={context}
        sentence={`Anteckning: ${String(item.payload.text)}`}
      />
    ));
    try {
      renderTimeline({
        [URL]: page([
          item('i2', '2026-11-30T12:00:00Z', { action: 'restored' }),
          item('n1', '2026-11-30T11:30:00Z', { text: 'Ringde kunden' }, { kind: 'note' }),
          item('x1', '2026-11-30T11:20:00Z', {}, { kind: 'unknown-kind' }),
          item('i1', '2026-11-30T11:00:00Z', { action: 'deleted' }),
        ]),
      });

      const list = await screen.findByRole('list');
      const sentences = within(list)
        .getAllByRole('listitem')
        .map((li) => li.querySelector('p')?.firstChild?.textContent);
      expect(sentences).toEqual([
        'Anna Berg återställde organisationen',
        'Anteckning: Ringde kunden',
        'Anna Berg flyttade organisationen till papperskorgen',
      ]);
    } finally {
      unregister();
    }
  });

  it('shows the empty state', async () => {
    renderTimeline({ [URL]: page([]) });

    expect(await screen.findByText('Ingen historik ännu.')).toBeInTheDocument();
  });

  it('shows an error when the timeline cannot be loaded', async () => {
    mockApi({});
    render(
      <QueryClientProvider client={createQueryClient()}>
        <OrgReactContext.Provider value={TEST_ORG as unknown as OrgContextValue}>
          <RecordTimeline entityType="deal" entityId="d1" now={NOW} />
        </OrgReactContext.Provider>
      </QueryClientProvider>,
    );

    await waitFor(() => expect(screen.getByRole('alert')).toBeInTheDocument());
  });
});
