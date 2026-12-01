import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { noContent, renderApp, signedInMember } from '@/test/renderApp';

const CALENDAR = '/api/o/exempel/settings/calendar';
const RANGES = '/api/o/exempel/settings/calendar/ranges';
const HOLIDAYS = '/api/o/exempel/calendar/holidays';
const FOLLOW_UPS = '/api/o/exempel/settings/follow-ups';
const PREVIEW = '/api/o/exempel/settings/follow-ups/preview';

function calendar(overrides: Record<string, unknown> = {}) {
  return {
    id: 'o1',
    time_zone: 'Europe/Stockholm',
    working_weekdays: [1, 2, 3, 4, 5],
    afton_rules: {
      trettondagsafton: 'working',
      valborgsmassoafton: 'working',
      midsommarafton: 'non_working',
      allhelgonaafton: 'working',
      julafton: 'non_working',
      nyarsafton: 'non_working',
    },
    updated_at: '2026-03-01T10:00:00+00:00',
    updated_by: { id: 'u1', name: 'Anna Berg' },
    can_edit: true,
    ...overrides,
  };
}

function followUps(overrides: Record<string, unknown> = {}) {
  return {
    id: 'o1',
    auto_follow_up_enabled: true,
    first_wait_working_days: 4,
    next_wait_working_days: 4,
    max_attempts: 3,
    reply_scope: 'company',
    auto_create_for: 'crm_outreach',
    default_owner: 'sender',
    stop_stage_ids: [],
    updated_at: '2026-03-01T10:00:00+00:00',
    updated_by: { id: 'u1', name: 'Anna Berg' },
    can_edit: true,
    ...overrides,
  };
}

const PIPELINES = {
  pipelines: [
    {
      id: 'p1',
      name: 'Försäljning',
      kind: 'sales',
      is_default: true,
      currency: 'SEK',
      stages: [
        {
          id: 's1',
          key: 'lead',
          name: 'Lead',
          category: 'open',
          probability: null,
          color: null,
          position: 1,
        },
        {
          id: 's2',
          key: 'mote',
          name: 'Möte bokat',
          category: 'open',
          probability: null,
          color: null,
          position: 2,
        },
        {
          id: 's3',
          key: 'won',
          name: 'Vunnen',
          category: 'won',
          probability: null,
          color: null,
          position: 3,
        },
      ],
    },
  ],
};

function bodyOf(init: RequestInit | undefined) {
  return JSON.parse(String(init?.body)) as Record<string, unknown>;
}

function calendarApi(extra: Record<string, (init?: RequestInit) => Response> = {}) {
  return signedInMember('production', {
    [`GET ${CALENDAR}`]: () => Response.json(calendar()),
    [`GET ${RANGES}`]: () => Response.json({ ranges: [] }),
    [`GET ${HOLIDAYS}`]: () =>
      Response.json({
        year: 2026,
        holidays: [
          { date: '2026-12-24', key: 'julafton', kind: 'afton', is_working: false },
          { date: '2026-12-25', key: 'juldagen', kind: 'public', is_working: false },
        ],
      }),
    ...extra,
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('WorkingDaysSettingsPage', () => {
  it('saves weekdays and afton rules with the loaded version', async () => {
    const fetchMock = calendarApi({
      [`PUT ${CALENDAR}`]: () =>
        Response.json(calendar({ updated_at: '2026-03-02T10:00:00+00:00' })),
    });
    renderApp('/o/exempel/settings/working-days');

    const friday = await screen.findByLabelText('Fre');
    expect(screen.getByDisplayValue('Europe/Stockholm')).toBeDisabled();
    expect(await screen.findByText('Julafton')).toBeInTheDocument();
    fireEvent.click(friday);
    fireEvent.click(screen.getByLabelText('Valborgsmässoafton är ledig'));
    fireEvent.click(screen.getByRole('button', { name: 'Spara' }));

    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'PUT')).toBe(true),
    );
    const put = fetchMock.mock.calls.find(([, init]) => init?.method === 'PUT');
    expect(bodyOf(put?.[1])).toEqual({
      working_weekdays: [1, 2, 3, 4],
      afton_rules: { ...calendar().afton_rules, valborgsmassoafton: 'non_working' },
      expected_updated_at: '2026-03-01T10:00:00+00:00',
    });
  });

  it('requires at least one working weekday', async () => {
    calendarApi();
    renderApp('/o/exempel/settings/working-days');
    await screen.findByLabelText('Mån');
    for (const day of ['Mån', 'Tis', 'Ons', 'Tor', 'Fre']) {
      fireEvent.click(screen.getByLabelText(day));
    }
    expect(screen.getByText('Minst en arbetsdag i veckan krävs')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Spara' })).toBeDisabled();
  });

  it('shows the conflict message when someone else saved first', async () => {
    calendarApi({
      [`PUT ${CALENDAR}`]: () => Response.json({ error: { code: 'stale_write' } }, { status: 409 }),
    });
    renderApp('/o/exempel/settings/working-days');
    fireEvent.click(await screen.findByLabelText('Lör'));
    fireEvent.click(screen.getByRole('button', { name: 'Spara' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Inställningarna har ändrats av någon annan. Ladda om sidan.',
    );
  });

  it('validates a new period before sending it', async () => {
    const fetchMock = calendarApi({
      [`POST ${RANGES}`]: () =>
        Response.json(
          {
            range: {
              id: 'r1',
              start_date: '2026-07-06',
              end_date: '2026-07-31',
              label: 'Industrisemester',
              deleted_at: null,
            },
          },
          { status: 201 },
        ),
    });
    renderApp('/o/exempel/settings/working-days');
    fireEvent.click(await screen.findByRole('button', { name: 'Lägg till ledig period' }));
    const form = screen.getByLabelText('Beskrivning').closest('form')!;
    fireEvent.change(within(form).getByLabelText('Från'), { target: { value: '2026-07-31' } });
    fireEvent.change(within(form).getByLabelText('Till'), { target: { value: '2026-07-06' } });
    fireEvent.change(within(form).getByLabelText('Beskrivning'), {
      target: { value: 'Industrisemester' },
    });
    fireEvent.click(within(form).getByRole('button', { name: 'Spara' }));
    expect(await within(form).findByRole('alert')).toHaveTextContent(
      'Slutdatum kan inte vara före startdatum',
    );

    fireEvent.change(within(form).getByLabelText('Till'), { target: { value: '2026-12-31' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Spara' }));
    expect(await within(form).findByRole('alert')).toHaveTextContent(
      'En period kan vara högst 92 dagar',
    );
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(false);

    fireEvent.change(within(form).getByLabelText('Från'), { target: { value: '2026-07-06' } });
    fireEvent.change(within(form).getByLabelText('Till'), { target: { value: '2026-07-31' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Spara' }));
    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(true),
    );
    const post = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST');
    expect(bodyOf(post?.[1])).toEqual({
      start_date: '2026-07-06',
      end_date: '2026-07-31',
      label: 'Industrisemester',
    });
  });

  it('deletes and restores periods', async () => {
    let deleted = false;
    const range = (deletedAt: string | null) => ({
      id: 'r1',
      start_date: '2026-07-06',
      end_date: '2026-07-31',
      label: 'Industrisemester',
      deleted_at: deletedAt,
    });
    const fetchMock = calendarApi({
      [`GET ${RANGES}`]: () => Response.json({ ranges: deleted ? [] : [range(null)] }),
      [`GET ${RANGES}?include_deleted=true`]: () =>
        Response.json({ ranges: [range(deleted ? '2026-03-02T10:00:00+00:00' : null)] }),
      [`DELETE ${RANGES}/r1`]: () => {
        deleted = true;
        return noContent();
      },
      [`POST ${RANGES}/r1/restore`]: () => {
        deleted = false;
        return Response.json({ range: range(null) });
      },
    });
    renderApp('/o/exempel/settings/working-days');
    fireEvent.click(await screen.findByRole('button', { name: 'Ta bort' }));
    await waitFor(() => expect(screen.queryByText('Industrisemester')).not.toBeInTheDocument());

    fireEvent.click(screen.getByLabelText('Visa borttagna'));
    fireEvent.click(await screen.findByRole('button', { name: 'Återställ' }));
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(
          ([url, init]) => url === `${RANGES}/r1/restore` && init?.method === 'POST',
        ),
      ).toBe(true),
    );
  });

  it('is read-only for members', async () => {
    calendarApi({ [`GET ${CALENDAR}`]: () => Response.json(calendar({ can_edit: false })) });
    renderApp('/o/exempel/settings/working-days');
    expect(await screen.findByLabelText('Mån')).toBeDisabled();
    expect(screen.queryByRole('button', { name: 'Spara' })).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Lägg till ledig period' }),
    ).not.toBeInTheDocument();
  });
});

describe('FollowUpSettingsPage', () => {
  function followUpApi(extra: Record<string, (init?: RequestInit) => Response> = {}) {
    return signedInMember('production', {
      [`GET ${FOLLOW_UPS}`]: () => Response.json(followUps()),
      [`GET ${PREVIEW}`]: () =>
        Response.json({
          sent_on: '2026-12-23',
          due_on: '2027-01-04',
          first_wait_working_days: 4,
          auto_follow_up_enabled: true,
        }),
      'GET /api/o/exempel/pipelines': () => Response.json(PIPELINES),
      ...extra,
    });
  }

  it('shows the preview and saves the rules and stop stages', async () => {
    const fetchMock = followUpApi({
      [`PUT ${FOLLOW_UPS}`]: () =>
        Response.json(followUps({ updated_at: '2026-03-02T10:00:00+00:00' })),
    });
    renderApp('/o/exempel/settings/follow-ups');

    expect(
      await screen.findByText(/dyker kontakten upp i Följ upp idag mån 4 jan/),
    ).toBeInTheDocument();
    expect(screen.getByText(/idag \(ons 23 dec\)/)).toBeInTheDocument();
    expect(await screen.findByLabelText('Möte bokat')).toBeInTheDocument();
    // Won and lost stages always end follow-up and are not offered.
    expect(screen.queryByLabelText('Vunnen')).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Max antal uppföljningar'), { target: { value: '5' } });
    fireEvent.click(screen.getByLabelText('Möte bokat'));
    fireEvent.change(screen.getByLabelText('Ansvarig för uppföljningen'), {
      target: { value: 'record_owner' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Spara' }));

    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'PUT')).toBe(true),
    );
    const put = fetchMock.mock.calls.find(([, init]) => init?.method === 'PUT');
    expect(bodyOf(put?.[1])).toEqual({
      auto_follow_up_enabled: true,
      first_wait_working_days: 4,
      next_wait_working_days: 4,
      max_attempts: 5,
      reply_scope: 'company',
      auto_create_for: 'crm_outreach',
      default_owner: 'record_owner',
      stop_stage_ids: ['s2'],
      expected_updated_at: '2026-03-01T10:00:00+00:00',
    });
  });

  it('refuses out-of-range numbers on the client', async () => {
    followUpApi();
    renderApp('/o/exempel/settings/follow-ups');
    const attempts = await screen.findByLabelText('Max antal uppföljningar');
    fireEvent.change(attempts, { target: { value: '11' } });
    expect(screen.getByText('Ange ett heltal mellan 1 och 10')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Spara' })).toBeDisabled();
  });

  it('is read-only for members', async () => {
    followUpApi({ [`GET ${FOLLOW_UPS}`]: () => Response.json(followUps({ can_edit: false })) });
    renderApp('/o/exempel/settings/follow-ups');
    expect(await screen.findByLabelText('Max antal uppföljningar')).toBeDisabled();
    expect(screen.queryByRole('button', { name: 'Spara' })).not.toBeInTheDocument();
  });
});
