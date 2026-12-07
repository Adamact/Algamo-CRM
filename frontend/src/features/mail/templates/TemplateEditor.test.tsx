import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { renderApp, signedInMember } from '@/test/renderApp';

const BASE = '/api/o/exempel/email-templates';
const SHOW_ALL = 'Visa allt';

function template(id: string, extra: Record<string, unknown> = {}) {
  return {
    id,
    name: 'Första kontakt',
    purpose: 'outreach',
    attempt_number: null,
    language: 'sv',
    subject: 'Hej {kontakt.fornamn}',
    body: 'Hej!',
    is_default: false,
    created_at: '2026-11-30T10:00:00Z',
    updated_at: '2026-11-30T12:00:00Z',
    updated_by_user_id: 'u1',
    deleted_at: null,
    ...extra,
  };
}

const VARIABLES = {
  variables: [
    { key: 'kontakt.fornamn', label_sv: 'Kontakt – förnamn', label_en: 'Contact – first name' },
    { key: 'foretag.namn', label_sv: 'Företag – namn', label_en: 'Company – name' },
  ],
};

type Preview = {
  subject: string;
  body_text: string;
  body_html: string;
  missing: string[];
  unknown: unknown[];
};

function preview(extra: Partial<Preview> = {}): Preview {
  return {
    subject: 'Hej Exempel',
    body_text: 'Hej!',
    body_html: '<p>Hej!</p>',
    missing: [],
    unknown: [],
    ...extra,
  };
}

function setup(
  templates: unknown[],
  extra: Record<string, (init?: RequestInit) => Response> = {},
  previewFor: (body: {
    subject: string;
    body: string;
    contact_id: string | null;
  }) => Preview = () => preview(),
) {
  return signedInMember('production', {
    [`GET ${BASE}`]: () => Response.json({ templates }),
    [`GET ${BASE}/variables`]: () => Response.json(VARIABLES),
    [`POST ${BASE}/preview`]: (init) => Response.json(previewFor(JSON.parse(String(init?.body)))),
    'GET /api/o/exempel/members': () => Response.json({ members: [] }),
    'GET /api/o/exempel/mail/account': () =>
      Response.json({
        state: 'not_connected',
        account: null,
        linked_here: false,
        link_id: null,
        needs_reauth: false,
      }),
    ...extra,
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('TemplateEditor', () => {
  it('inserts a variable at the cursor position', async () => {
    setup([template('t1')]);
    renderApp('/o/exempel/settings/email-templates?mall=t1');

    const subject = (await screen.findByLabelText('Ämne')) as HTMLInputElement;
    fireEvent.focus(subject);
    subject.setSelectionRange(4, 4); // after "Hej "
    fireEvent.change(await screen.findByLabelText('Infoga variabel'), {
      target: { value: 'foretag.namn' },
    });
    await waitFor(() => expect(subject.value).toBe('Hej {foretag.namn}{kontakt.fornamn}'));
  });

  it('updates the preview after typing and marks missing values', async () => {
    const fetch = setup([template('t1')], {}, (body) =>
      body.body.includes('{foretag.namn}')
        ? preview({ body_html: '<p>Till </p>', missing: ['foretag.namn'] })
        : preview(),
    );
    renderApp('/o/exempel/settings/email-templates?mall=t1');

    fireEvent.change(await screen.findByLabelText('Meddelande'), {
      target: { value: 'Till {foretag.namn}' },
    });
    const missing = await screen.findByRole('list', { name: 'Variabler utan värde' });
    expect(within(missing).getByText('saknas')).toBeInTheDocument();
    expect(within(missing).getByText('{foretag.namn}')).toBeInTheDocument();
    // Debounced: the keystroke did not cause a request of its own immediately.
    const previews = fetch.mock.calls.filter(([url]) => url === `${BASE}/preview`);
    expect(previews.length).toBeLessThanOrEqual(2);
  });

  it('disables Spara and shows the suggestion for an unknown variable', async () => {
    setup([template('t1')], {}, (body) =>
      body.body.includes('fornman')
        ? preview({
            unknown: [
              { key: 'kontakt.fornman', suggestion: 'kontakt.fornamn', part: 'body', position: 4 },
            ],
          })
        : preview(),
    );
    renderApp('/o/exempel/settings/email-templates?mall=t1');

    fireEvent.change(await screen.findByLabelText('Meddelande'), {
      target: { value: 'Hej {kontakt.fornman}' },
    });
    expect(
      await screen.findByText('Okänd variabel: {kontakt.fornman}. Menade du {kontakt.fornamn}?'),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Spara' })).toBeDisabled();
  });

  it('previews with a contact from the active organization', async () => {
    const fetch = setup(
      [template('t1')],
      {
        'GET /api/o/exempel/people': () =>
          Response.json({
            people: [
              {
                id: 'p1',
                display_name: 'Åsa Öberg',
                company: { id: 'c1', name: 'Ängsbacka AB' },
              },
            ],
            total: 1,
            limit: 50,
            offset: 0,
          }),
      },
      (body) => (body.contact_id === 'p1' ? preview({ subject: 'Hej Åsa' }) : preview()),
    );
    renderApp('/o/exempel/settings/email-templates?mall=t1');

    fireEvent.click(await screen.findByRole('button', { name: 'Förhandsgranska med kontakt…' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Åsa Öberg, Ängsbacka AB' }));
    expect(await screen.findByText('Med Åsa Öberg')).toBeInTheDocument();
    expect(await screen.findByText('Hej Åsa')).toBeInTheDocument();
    const peopleCalls = fetch.mock.calls.filter(([url]) =>
      String(url).startsWith('/api/o/exempel/people'),
    );
    expect(peopleCalls.length).toBeGreaterThan(0);
  });

  it('keeps the text and names the other member on a conflicting save', async () => {
    setup([template('t1')], {
      [`PATCH ${BASE}/t1`]: () =>
        Response.json(
          { error: { code: 'stale_write', updated_by_name: 'Karin Söderberg', request_id: 'r' } },
          { status: 409 },
        ),
    });
    renderApp('/o/exempel/settings/email-templates?mall=t1');

    const body = await screen.findByLabelText('Meddelande');
    fireEvent.change(body, { target: { value: 'Min nya text' } });
    await waitFor(() => expect(screen.getByRole('button', { name: 'Spara' })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: 'Spara' }));

    expect(
      await screen.findByText(
        'Mallen har ändrats av Karin Söderberg. Ladda om för att se ändringen.',
      ),
    ).toBeInTheDocument();
    expect(screen.getByLabelText('Meddelande')).toHaveValue('Min nya text');
  });

  it('asks before replacing another default template', async () => {
    const fetch = setup(
      [template('t1'), template('t2', { name: 'Gamla standardmallen', is_default: true })],
      {
        [`PATCH ${BASE}/t1`]: () =>
          Response.json({ template: template('t1', { is_default: true }) }),
      },
    );
    renderApp('/o/exempel/settings/email-templates?mall=t1');

    fireEvent.click(
      await screen.findByRole('checkbox', { name: 'Standardmall för Första kontakt' }),
    );
    const dialog = screen.getByRole('alertdialog');
    expect(
      within(dialog).getByText('Ersätt Gamla standardmallen som standardmall?'),
    ).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Ersätt' }));
    expect(screen.getByRole('checkbox', { name: 'Standardmall för Första kontakt' })).toBeChecked();

    await waitFor(() => expect(screen.getByRole('button', { name: 'Spara' })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: 'Spara' }));
    await waitFor(() =>
      expect(fetch).toHaveBeenCalledWith(
        `${BASE}/t1`,
        expect.objectContaining({ method: 'PATCH' }),
      ),
    );
    const call = fetch.mock.calls.find(
      ([url, init]) => url === `${BASE}/t1` && init?.method === 'PATCH',
    );
    expect(JSON.parse(String(call?.[1]?.body))).toEqual({
      is_default: true,
      expected_updated_at: '2026-11-30T12:00:00Z',
    });
  });

  it('asks which attempt a follow-up template is for and saves it (#92)', async () => {
    const previews: unknown[] = [];
    const fetch = setup(
      [template('t1')],
      {
        [`PATCH ${BASE}/t1`]: (init) =>
          Response.json({
            template: template('t1', JSON.parse(String(init?.body)) as Record<string, unknown>),
          }),
      },
      (body) => {
        previews.push(body);
        return preview();
      },
    );
    renderApp('/o/exempel/settings/email-templates?mall=t1');

    const purpose = await screen.findByLabelText('Syfte');
    expect(screen.queryByLabelText('Används för uppföljning nr')).not.toBeInTheDocument();
    fireEvent.change(purpose, { target: { value: 'follow_up' } });
    const attempt = screen.getByLabelText('Används för uppföljning nr');
    expect(attempt).toHaveValue('');
    expect(
      within(attempt)
        .getAllByRole('option')
        .map((option) => option.textContent),
    ).toEqual(['Alla', ...Array.from({ length: 10 }, (_, index) => String(index + 1))]);
    fireEvent.change(attempt, { target: { value: '2' } });
    expect(
      screen.getByRole('checkbox', { name: 'Standardmall för uppföljning nr 2' }),
    ).toBeInTheDocument();
    // The preview renders {uppfoljning.forsok} and the month name for this template.
    await waitFor(() =>
      expect(previews.at(-1)).toMatchObject({ language: 'sv', attempt_number: 2 }),
    );

    await waitFor(() => expect(screen.getByRole('button', { name: 'Spara' })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: 'Spara' }));
    await waitFor(() =>
      expect(fetch).toHaveBeenCalledWith(
        `${BASE}/t1`,
        expect.objectContaining({ method: 'PATCH' }),
      ),
    );
    const call = fetch.mock.calls.find(
      ([url, init]) => url === `${BASE}/t1` && init?.method === 'PATCH',
    );
    expect(JSON.parse(String(call?.[1]?.body))).toEqual({
      purpose: 'follow_up',
      attempt_number: 2,
      expected_updated_at: '2026-11-30T12:00:00Z',
    });
  });

  it('clears the attempt when a follow-up template gets another purpose', async () => {
    const fetch = setup(
      [template('t1', { name: 'Uppföljning 2', purpose: 'follow_up', attempt_number: 2 })],
      {
        [`PATCH ${BASE}/t1`]: () => Response.json({ template: template('t1') }),
      },
    );
    renderApp('/o/exempel/settings/email-templates?mall=t1');

    expect(await screen.findByLabelText('Används för uppföljning nr')).toHaveValue('2');
    fireEvent.change(screen.getByLabelText('Syfte'), { target: { value: 'outreach' } });
    expect(screen.queryByLabelText('Används för uppföljning nr')).not.toBeInTheDocument();

    await waitFor(() => expect(screen.getByRole('button', { name: 'Spara' })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: 'Spara' }));
    await waitFor(() =>
      expect(fetch).toHaveBeenCalledWith(
        `${BASE}/t1`,
        expect.objectContaining({ method: 'PATCH' }),
      ),
    );
    const call = fetch.mock.calls.find(
      ([url, init]) => url === `${BASE}/t1` && init?.method === 'PATCH',
    );
    expect(JSON.parse(String(call?.[1]?.body))).toEqual({
      purpose: 'outreach',
      attempt_number: null,
      expected_updated_at: '2026-11-30T12:00:00Z',
    });
  });

  it('sends the attempt of a new template only for follow-ups', async () => {
    const created: Record<string, unknown>[] = [];
    setup([], {
      [`POST ${BASE}`]: (init) => {
        const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
        created.push(body);
        return Response.json({ template: template(`n${created.length}`, body) }, { status: 201 });
      },
    });
    renderApp('/o/exempel/settings/email-templates?mall=ny');

    fireEvent.change(await screen.findByLabelText('Namn'), { target: { value: 'Sista' } });
    fireEvent.change(screen.getByLabelText('Syfte'), { target: { value: 'follow_up' } });
    fireEvent.change(screen.getByLabelText('Används för uppföljning nr'), {
      target: { value: '3' },
    });
    fireEvent.change(screen.getByLabelText('Ämne'), { target: { value: 'Sista uppföljning' } });
    fireEvent.change(screen.getByLabelText('Meddelande'), { target: { value: 'Hej!' } });
    await waitFor(() => expect(screen.getByRole('button', { name: 'Spara' })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: 'Spara' }));
    await waitFor(() => expect(created).toHaveLength(1));
    expect(created[0]).toMatchObject({ purpose: 'follow_up', attempt_number: 3 });
  });

  it('leaves the attempt out of a new template for first contact', async () => {
    const created: Record<string, unknown>[] = [];
    setup([], {
      [`POST ${BASE}`]: (init) => {
        const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
        created.push(body);
        return Response.json({ template: template('n1', body) }, { status: 201 });
      },
    });
    renderApp('/o/exempel/settings/email-templates?mall=ny');

    fireEvent.change(await screen.findByLabelText('Namn'), { target: { value: 'Hälsning' } });
    expect(screen.queryByLabelText('Används för uppföljning nr')).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Ämne'), { target: { value: 'Hej' } });
    fireEvent.change(screen.getByLabelText('Meddelande'), { target: { value: 'Hej!' } });
    await waitFor(() => expect(screen.getByRole('button', { name: 'Spara' })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: 'Spara' }));
    await waitFor(() => expect(created).toHaveLength(1));
    expect(created[0]).toMatchObject({ purpose: 'outreach' });
    expect(created[0]).not.toHaveProperty('attempt_number');
  });

  it('shows subject and body changes in the Historik tab', async () => {
    setup([template('t1')], {
      'GET /api/o/exempel/meta/entities': () =>
        Response.json({
          entities: [
            {
              entity_type: 'email_template',
              singular_key: 'entities.email_template.singular',
              definite_key: 'entities.email_template.definite',
              href_template: '/o/{org_slug}/settings/email-templates?mall={id}',
              ownable: null,
              fields: {
                subject: {
                  type: 'text',
                  label_key: 'fields.email_template.subject.label',
                  options: null,
                },
                body: {
                  type: 'longtext',
                  label_key: 'fields.email_template.body.label',
                  options: null,
                },
              },
            },
          ],
        }),
      'GET /api/o/exempel/timeline/email_template/t1': () =>
        Response.json({
          items: [
            {
              kind: 'history',
              id: 'h1',
              occurred_at: '2026-11-30T12:00:00Z',
              actor: {
                type: 'user',
                user_id: 'u1',
                name: 'Anna Berg',
                inactive: false,
                unknown: false,
              },
              source: 'ui',
              payload: {
                entity_type: 'email_template',
                action: 'updated',
                event_count: 2,
                changes: [
                  { field: 'subject', old: 'Hej', new: 'Hej {kontakt.fornamn}' },
                  { field: 'body', old: 'Kort', new: 'En mycket längre text '.repeat(20) },
                ],
              },
            },
          ],
          next_cursor: null,
          users: { u1: { name: 'Anna Berg', inactive: false, unknown: false } },
          records: {},
        }),
    });
    renderApp('/o/exempel/settings/email-templates?mall=t1');

    fireEvent.click(await screen.findByRole('tab', { name: 'Historik' }));
    expect(await screen.findByText(/Anna Berg ändrade Ämne och Text/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Visa ändringar' }));
    expect(await screen.findByText(/Hej \{kontakt\.fornamn\}/)).toBeInTheDocument();
    // The long body is collapsed until asked for.
    expect(screen.getByRole('button', { name: SHOW_ALL })).toBeInTheDocument();
  });
});
