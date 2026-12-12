import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { Goal } from '@/api/goals';
import { renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

import { validateGoal } from './GoalsSettingsPage';

const API = '/api/o/exempel/settings/goals';

function goal(extra: Partial<Goal> = {}): Goal {
  return {
    id: 'g1',
    name: 'Sponsring säsong 2026/27',
    pipeline_id: null,
    period_start: '2026-07-01',
    period_end: '2027-06-30',
    target_amount_minor: 60_000_000,
    currency: 'SEK',
    include_in_kind: true,
    show_on_dashboard: true,
    created_at: '2026-12-01T10:00:00Z',
    updated_at: '2026-12-01T10:00:00Z',
    archived_at: null,
    ...extra,
  };
}

const PIPELINES = () =>
  Response.json({
    pipelines: [
      {
        id: 'p1',
        name: 'Försäljning',
        kind: 'sales',
        currency: 'SEK',
        is_default: true,
        stages: [],
      },
      {
        id: 'p2',
        name: 'Sponsring',
        kind: 'sponsorship',
        currency: 'SEK',
        is_default: false,
        stages: [],
      },
    ],
  });

const MEMBER = () =>
  Response.json({
    ...TEST_ORG,
    membership: { role: 'member', title: null },
    permissions: TEST_ORG.permissions.filter((p) => p !== 'org.settings.update'),
  });

function body(mock: ReturnType<typeof vi.fn>, call = 0): unknown {
  return JSON.parse(String((mock.mock.calls[call] as unknown as [RequestInit])[0].body));
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('Inställningar → Mål (#99)', () => {
  it('creates a goal for one pipeline', async () => {
    let goals: Goal[] = [];
    const create = vi.fn(() => {
      goals = [goal({ pipeline_id: 'p2', include_in_kind: false })];
      return Response.json({ goal: goals[0] }, { status: 201 });
    });
    signedInMember('production', {
      'GET /api/o/exempel/pipelines': PIPELINES,
      [`GET ${API}`]: () => Response.json({ goals, can_edit: true }),
      [`POST ${API}`]: create,
    });
    renderApp('/o/exempel/settings/goals');

    expect(await screen.findByText('Inga mål än.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Nytt mål' }));
    const form = screen.getByRole('form', { name: 'Nytt mål' });
    fireEvent.change(within(form).getByLabelText('Namn'), {
      target: { value: ' Sponsring säsong 2026/27 ' },
    });
    await waitFor(() =>
      expect(within(form).getByRole('option', { name: 'Sponsring' })).toBeInTheDocument(),
    );
    fireEvent.change(within(form).getByLabelText('Pipeline'), { target: { value: 'p2' } });
    fireEvent.change(within(form).getByLabelText('Från'), { target: { value: '2026-07-01' } });
    fireEvent.change(within(form).getByLabelText('Till'), { target: { value: '2027-06-30' } });
    fireEvent.change(within(form).getByLabelText('Mål (kr)'), { target: { value: '600 000' } });
    fireEvent.click(within(form).getByLabelText('Räkna med produkter, tjänster och rabatter'));
    fireEvent.click(within(form).getByRole('button', { name: 'Spara' }));

    await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
    expect(body(create)).toEqual({
      name: 'Sponsring säsong 2026/27',
      pipeline_id: 'p2',
      period_start: '2026-07-01',
      period_end: '2027-06-30',
      target_amount_minor: 60_000_000,
      include_in_kind: false,
      show_on_dashboard: true,
    });
    expect(await screen.findByText('Sponsring säsong 2026/27')).toBeInTheDocument();
    expect(screen.getByText(/Endast pengar · Visas på översikten/)).toBeInTheDocument();
    expect(screen.queryByRole('form')).not.toBeInTheDocument();
  });

  it('checks the form before sending, and explains a stale save', async () => {
    const patch = vi.fn(() =>
      Response.json({ error: { code: 'stale_write', request_id: 'r' } }, { status: 409 }),
    );
    signedInMember('production', {
      'GET /api/o/exempel/pipelines': PIPELINES,
      [`GET ${API}`]: () => Response.json({ goals: [goal()], can_edit: true }),
      [`PATCH ${API}/g1`]: patch,
    });
    renderApp('/o/exempel/settings/goals');

    fireEvent.click(
      await screen.findByRole('button', { name: 'Redigera Sponsring säsong 2026/27' }),
    );
    const form = screen.getByRole('form', { name: 'Redigera Sponsring säsong 2026/27' });
    fireEvent.change(within(form).getByLabelText('Till'), { target: { value: '2026-06-30' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Spara' }));
    expect(within(form).getByRole('alert')).toHaveTextContent(
      'Tilldatum kan inte vara före från-datum.',
    );
    // The error belongs to Till: marked, described by the message, and focused.
    const till = within(form).getByLabelText('Till');
    expect(till).toHaveAttribute('aria-invalid', 'true');
    expect(till).toHaveAccessibleDescription('Tilldatum kan inte vara före från-datum.');
    expect(till).toHaveFocus();
    expect(patch).not.toHaveBeenCalled();

    fireEvent.change(within(form).getByLabelText('Till'), { target: { value: '2027-06-30' } });
    fireEvent.change(within(form).getByLabelText('Mål (kr)'), { target: { value: '700 000' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Spara' }));
    await waitFor(() => expect(patch).toHaveBeenCalledTimes(1));
    expect(body(patch)).toMatchObject({
      target_amount_minor: 70_000_000,
      expected_updated_at: '2026-12-01T10:00:00Z',
    });
    expect(await within(form).findByRole('alert')).toHaveTextContent(
      'Någon annan har ändrat målet.',
    );
  });

  it('archives a goal and restores it from Visa arkiverade', async () => {
    let archived = false;
    const archive = vi.fn(() => {
      archived = true;
      return new Response(null, { status: 204 });
    });
    const restore = vi.fn(() => {
      archived = false;
      return Response.json({ goal: goal() });
    });
    signedInMember('production', {
      'GET /api/o/exempel/pipelines': PIPELINES,
      [`GET ${API}`]: () => Response.json({ goals: archived ? [] : [goal()], can_edit: true }),
      [`GET ${API}?include_archived=true`]: () =>
        Response.json({
          goals: [goal({ archived_at: archived ? '2026-12-08T10:00:00Z' : null })],
          can_edit: true,
        }),
      [`DELETE ${API}/g1`]: archive,
      [`POST ${API}/g1/restore`]: restore,
    });
    renderApp('/o/exempel/settings/goals');

    fireEvent.click(
      await screen.findByRole('button', { name: 'Arkivera Sponsring säsong 2026/27' }),
    );
    await waitFor(() => expect(archive).toHaveBeenCalledTimes(1));
    expect(await screen.findByText('Inga mål än.')).toBeInTheDocument();

    fireEvent.click(screen.getByLabelText('Visa arkiverade'));
    expect(await screen.findByText('Sponsring säsong 2026/27 (arkiverat)')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Återställ Sponsring säsong 2026/27' }));
    await waitFor(() => expect(restore).toHaveBeenCalledTimes(1));
    expect(await screen.findByText('Sponsring säsong 2026/27')).toBeInTheDocument();
  });

  it('lets members see goals but not change them', async () => {
    signedInMember('production', {
      'GET /api/o/exempel/context': MEMBER,
      'GET /api/o/exempel/pipelines': PIPELINES,
      [`GET ${API}`]: () => Response.json({ goals: [goal()], can_edit: false }),
    });
    renderApp('/o/exempel/settings/goals');

    expect(await screen.findByText('Sponsring säsong 2026/27')).toBeInTheDocument();
    const nav = screen.getByRole('navigation', { name: 'Inställningar' });
    expect(within(nav).getByRole('link', { name: 'Mål' })).toBeInTheDocument();
    expect(
      screen.getByText('Bara ägare och administratörer kan ändra inställningarna.'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Redigera|Arkivera|Nytt mål/ })).toBeNull();
  });

  it('validates like the server', () => {
    const ok = { name: 'Mål', from: '2027-01-01', to: '2027-03-31', target: '1 000' };
    expect(validateGoal(ok)).toEqual({ target: 100_000 });
    expect(validateGoal({ ...ok, name: '  ' })).toEqual({ error: 'goals.errors.nameRequired' });
    expect(validateGoal({ ...ok, name: 'x'.repeat(101) })).toEqual({
      error: 'goals.errors.nameLength',
    });
    expect(validateGoal({ ...ok, to: '' })).toEqual({ error: 'goals.errors.datesRequired' });
    expect(validateGoal({ ...ok, target: '0' })).toEqual({ error: 'goals.errors.target' });
    expect(validateGoal({ ...ok, target: 'många' })).toEqual({ error: 'goals.errors.target' });
  });
});
