import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { EspConnection, EspOverview, NewsletterSegment } from '@/api/newsletterEsp';
import { renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

const BASE = '/api/o/exempel/settings/newsletter';
const PAGE = '/o/exempel/settings/newsletter-esp';
// Fictional (R2): what an admin pastes; it must never be rendered or cached.
const PASTED = 'fiktiv-brevo-nyckel-c3d4';

function connection(extra: Partial<EspConnection> = {}): EspConnection {
  return {
    provider: 'brevo',
    api_key_hint: '…c3d4',
    audience_list_id: '17',
    audience_list_name: 'Alla mottagare',
    status: 'active',
    last_error: null,
    last_sync_at: '2026-12-13T09:00:00Z',
    last_sync_result: { upserted: 12, removed: 2, deleted: 1, audience: 40, segments: 1 },
    sync_requested: false,
    connected_at: '2026-12-01T09:00:00Z',
    webhook_registered: false,
    webhook_registered_at: null,
    last_webhook_at: null,
    last_reconciled_at: null,
    last_reconcile_result: null,
    webhook_warning: false,
    ...extra,
  };
}

const SEGMENT: NewsletterSegment = {
  id: 'seg1',
  name: 'Ekonomichefer',
  saved_view_id: 'v1',
  saved_view_name: 'Ekonomichefer i Stockholm',
  esp_list_id: '21',
  is_active: true,
  created_at: '2026-12-02T09:00:00Z',
  updated_at: '2026-12-02T09:00:00Z',
};

function overview(extra: Partial<EspOverview> = {}): EspOverview {
  return { connection: connection(), providers: ['brevo'], segments: [], ...extra };
}

const VIEWS = {
  views: [
    {
      id: 'v1',
      object_type: 'person',
      name: 'Ekonomichefer i Stockholm',
      visibility: 'organization',
    },
    { id: 'v2', object_type: 'person', name: 'Mina egna', visibility: 'private' },
  ],
};

function bodyOf(init: RequestInit | undefined): Record<string, unknown> {
  return JSON.parse(String(init?.body)) as Record<string, unknown>;
}

const MEMBER = () =>
  Response.json({
    ...TEST_ORG,
    membership: { role: 'member', title: null },
    permissions: TEST_ORG.permissions.filter((p) => p !== 'org.settings.update'),
  });

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('Inställningar → Nyhetsbrev → E-posttjänst (#146)', () => {
  it('connects with a write-only key that is never shown or cached', async () => {
    const save = vi.fn<(init?: RequestInit) => Response>(() => Response.json(overview()));
    signedInMember('production', {
      [`GET ${BASE}/esp`]: () => Response.json(overview({ connection: null })),
      [`PUT ${BASE}/esp`]: save,
    });
    const { client } = renderApp(PAGE);

    expect(
      await screen.findByText(/CRM:et skickar aldrig nyhetsbrev\. Du skriver och skickar/),
    ).toBeInTheDocument();
    const form = await screen.findByRole('form', { name: 'Anslut e-posttjänst' });
    const key = within(form).getByLabelText('API-nyckel');
    expect(key).toHaveAttribute('type', 'password');
    fireEvent.change(key, { target: { value: PASTED } });
    fireEvent.click(within(form).getByRole('button', { name: 'Anslut' }));

    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
    expect(bodyOf(save.mock.calls[0]?.[0])).toEqual({
      provider: 'brevo',
      api_key: PASTED,
      audience_list_name: 'Alla mottagare',
    });
    const card = await screen.findByRole('region', { name: 'Anslutning' });
    expect(within(card).getByText('…c3d4')).toBeInTheDocument();
    expect(document.body.innerHTML).not.toContain(PASTED);
    const cached = client
      .getQueryCache()
      .getAll()
      .map((query) => JSON.stringify(query.state.data ?? null));
    expect(cached.join('')).not.toContain(PASTED);
    // Nothing on the page sends anything.
    expect(screen.queryByRole('button', { name: /skicka/i })).toBeNull();
    expect(screen.getByRole('link', { name: /Öppna Brevo/ })).toHaveAttribute(
      'href',
      'https://app.brevo.com/',
    );
  });

  it('shows the result of "Testa anslutning" inline', async () => {
    const answers = [
      Response.json({ ok: true, code: null }),
      Response.json({ ok: false, code: 'auth_failed' }),
    ];
    signedInMember('production', {
      [`GET ${BASE}/esp`]: () => Response.json(overview()),
      [`POST ${BASE}/esp/test`]: () => answers.shift()!,
    });
    renderApp(PAGE);

    const card = await screen.findByRole('region', { name: 'Anslutning' });
    fireEvent.click(within(card).getByRole('button', { name: 'Testa anslutning' }));
    expect(await within(card).findByText('Anslutningen fungerar.')).toBeInTheDocument();
    fireEvent.click(within(card).getByRole('button', { name: 'Testa anslutning' }));
    expect(
      await within(card).findByText('Anslutningen fungerar inte: API-nyckeln fungerar inte längre'),
    ).toBeInTheDocument();
  });

  it('disconnects after a confirmation that says the lists stay', async () => {
    let connected = true;
    const remove = vi.fn(() => {
      connected = false;
      return Response.json({ pending_erasures: 2 });
    });
    signedInMember('production', {
      [`GET ${BASE}/esp`]: () => Response.json(overview(connected ? {} : { connection: null })),
      [`DELETE ${BASE}/esp`]: remove,
    });
    renderApp(PAGE);

    const card = await screen.findByRole('region', { name: 'Anslutning' });
    fireEvent.click(within(card).getByRole('button', { name: 'Koppla från' }));
    const dialog = screen.getByRole('alertdialog', { name: 'Koppla från e-posttjänsten?' });
    expect(within(dialog).getByText(/Listorna i e-posttjänsten lämnas som de är/)).toBeVisible();
    expect(remove).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Koppla från' }));

    await waitFor(() => expect(remove).toHaveBeenCalledTimes(1));
    expect(await screen.findByText(/Listorna finns kvar i e-posttjänsten/)).toBeInTheDocument();
    expect(screen.getByText(/2 raderade kontakter hann inte tas bort/)).toBeInTheDocument();
    expect(await screen.findByRole('form', { name: 'Anslut e-posttjänst' })).toBeInTheDocument();
  });

  it('creates, renames, deactivates and deletes a segment from a shared people view', async () => {
    let segments: NewsletterSegment[] = [];
    const create = vi.fn((init?: RequestInit) => {
      segments = [{ ...SEGMENT, ...bodyOf(init) } as NewsletterSegment];
      return Response.json({ segment: segments[0] }, { status: 201 });
    });
    const patch = vi.fn((init?: RequestInit) => {
      segments = [{ ...segments[0]!, ...bodyOf(init) } as NewsletterSegment];
      return Response.json({ segment: segments[0] });
    });
    const remove = vi.fn(() => {
      segments = [];
      return new Response(null, { status: 204 });
    });
    signedInMember('production', {
      [`GET ${BASE}/esp`]: () => Response.json(overview({ segments })),
      'GET /api/o/exempel/views': () => Response.json(VIEWS),
      [`POST ${BASE}/segments`]: create,
      [`PATCH ${BASE}/segments/seg1`]: patch,
      [`DELETE ${BASE}/segments/seg1`]: remove,
    });
    renderApp(PAGE);

    const section = await screen.findByRole('region', { name: 'Segment' });
    expect(within(section).getByText('Inga segment än.')).toBeInTheDocument();
    fireEvent.click(within(section).getByRole('button', { name: 'Nytt segment' }));
    const dialog = screen.getByRole('dialog', { name: 'Nytt segment' });
    expect(dialog).toHaveAccessibleDescription(
      'Segmentet innehåller bara personer i vyn som också får ta emot nyhetsbrev.',
    );
    await within(dialog).findByRole('option', { name: 'Ekonomichefer i Stockholm' });
    // A private view would change the list behind everyone's back.
    expect(within(dialog).queryByRole('option', { name: 'Mina egna' })).toBeNull();
    fireEvent.change(within(dialog).getByLabelText('Namn'), {
      target: { value: 'Ekonomichefer' },
    });
    fireEvent.change(within(dialog).getByLabelText('Vy'), { target: { value: 'v1' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Skapa segment' }));

    await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
    expect(bodyOf(create.mock.calls[0]?.[0])).toEqual({
      name: 'Ekonomichefer',
      saved_view_id: 'v1',
      is_active: true,
    });
    const row = (await within(section).findByText('Ekonomichefer')).closest('tr')!;
    expect(within(row).getByText('Ekonomichefer i Stockholm')).toBeInTheDocument();

    fireEvent.click(within(row).getByRole('button', { name: 'Ändra Ekonomichefer' }));
    const edit = screen.getByRole('dialog', { name: 'Ändra segment' });
    fireEvent.change(within(edit).getByLabelText('Namn'), {
      target: { value: 'Controllers' },
    });
    fireEvent.click(within(edit).getByLabelText('Aktiv'));
    fireEvent.click(within(edit).getByRole('button', { name: 'Spara' }));
    await waitFor(() => expect(patch).toHaveBeenCalledTimes(1));
    expect(bodyOf(patch.mock.calls[0]?.[0])).toMatchObject({
      name: 'Controllers',
      is_active: false,
    });
    const renamed = (await within(section).findByText('Controllers')).closest('tr')!;
    expect(within(renamed).getByText('Inaktiv')).toBeInTheDocument();

    fireEvent.click(within(renamed).getByRole('button', { name: 'Ta bort Controllers' }));
    const confirm = screen.getByRole('alertdialog', { name: 'Ta bort segmentet Controllers?' });
    expect(within(confirm).getByText(/Listan i e-posttjänsten lämnas kvar/)).toBeVisible();
    fireEvent.click(within(confirm).getByRole('button', { name: 'Ta bort' }));
    await waitFor(() => expect(remove).toHaveBeenCalledTimes(1));
    expect(await within(section).findByText('Inga segment än.')).toBeInTheDocument();
  });

  it('syncs now once per click burst and shows the new counts without a reload', async () => {
    let state = connection();
    const sync = vi.fn(() => {
      state = connection({ sync_requested: true });
      return Response.json({ requested: true }, { status: 202 });
    });
    let polls = 0;
    signedInMember('production', {
      [`GET ${BASE}/esp`]: () => {
        if (state.sync_requested && ++polls > 1) {
          // The worker ran the sync.
          state = connection({
            last_sync_at: '2026-12-13T10:00:00Z',
            last_sync_result: { upserted: 30, removed: 0, deleted: 0, audience: 55 },
          });
        }
        return Response.json(overview({ connection: state }));
      },
      [`POST ${BASE}/esp/sync`]: sync,
    });
    renderApp(PAGE);

    const card = await screen.findByRole('region', { name: 'Synk' });
    expect(
      within(card).getByText(/12 tillagda eller uppdaterade, 2 borttagna från listor, 1 raderade/),
    ).toBeInTheDocument();
    const button = within(card).getByRole('button', { name: 'Synka nu' });
    fireEvent.click(button);
    fireEvent.click(button);

    await waitFor(() => expect(sync).toHaveBeenCalledTimes(1));
    expect(
      await within(card).findByText(/30 tillagda eller uppdaterade/, {}, { timeout: 5000 }),
    ).toBeInTheDocument();
    expect(within(card).getByText('55 personer får nyhetsbrevet.')).toBeInTheDocument();
    expect(sync).toHaveBeenCalledTimes(1);
  });

  it('says why the sync failed', async () => {
    signedInMember('production', {
      [`GET ${BASE}/esp`]: () =>
        Response.json(
          overview({
            connection: connection({
              status: 'error',
              last_error: 'auth_failed',
              last_sync_result: { error: 'auth_failed' },
            }),
          }),
        ),
    });
    renderApp(PAGE);

    expect(
      await screen.findByText('Synken misslyckades: API-nyckeln fungerar inte längre'),
    ).toBeInTheDocument();
  });

  it('registers the webhook and warns when webhooks stop arriving', async () => {
    const register = vi.fn(() =>
      Response.json(
        overview({
          connection: connection({
            webhook_registered: true,
            webhook_registered_at: '2026-12-13T09:05:00Z',
          }),
        }),
      ),
    );
    signedInMember('production', {
      [`GET ${BASE}/esp`]: () =>
        Response.json(overview({ connection: connection({ webhook_warning: true }) })),
      [`POST ${BASE}/esp/webhook`]: register,
    });
    renderApp(PAGE);

    const card = await screen.findByRole('region', { name: 'Webhook' });
    expect(within(card).getByRole('alert')).toHaveTextContent('Webhooks verkar inte komma fram');
    fireEvent.click(within(card).getByRole('button', { name: 'Registrera webhook' }));
    await waitFor(() => expect(register).toHaveBeenCalledTimes(1));
    expect(
      await within(card).findByRole('button', { name: 'Registrera om webhook' }),
    ).toBeInTheDocument();
  });

  it('keeps each organization in its own query key', async () => {
    signedInMember('production', { [`GET ${BASE}/esp`]: () => Response.json(overview()) });
    const { client } = renderApp(PAGE);

    await screen.findByRole('region', { name: 'Anslutning' });
    const keys = client
      .getQueryCache()
      .getAll()
      .map((query) => query.queryKey)
      .filter((key) => key.includes('esp'));
    expect(keys).toEqual([['org', 'exempel', 'settings', 'newsletter', 'esp']]);
  });

  it('is hidden from and blocked for members', async () => {
    const read = vi.fn(() => Response.json(overview()));
    signedInMember('production', {
      'GET /api/o/exempel/context': MEMBER,
      [`GET ${BASE}/esp`]: read,
    });
    renderApp(PAGE);

    const nav = await screen.findByRole('navigation', { name: 'Inställningar' });
    expect(within(nav).queryByRole('link', { name: /E-posttjänst/ })).toBeNull();
    expect(screen.queryByRole('region', { name: 'Anslutning' })).toBeNull();
    expect(read).not.toHaveBeenCalled();
  });
});
