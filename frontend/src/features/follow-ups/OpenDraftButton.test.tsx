import { type QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { FollowUp, QueueDraftState } from '@/api/followUps';
import type { RecordRow } from '@/api/records';
import type { TimelineItemData } from '@/api/timeline';
import { RecordTimeline } from '@/components/timeline/RecordTimeline';
import { ToastProvider } from '@/components/toast/Toast';
import { mailAccountKey } from '@/features/mail/api';
import { mailPreferencesKey } from '@/features/mail/compose/api';
import { downloadFile, openMailto } from '@/features/mail/compose/openDraft';
import { createQueryClient } from '@/lib/queryClient';
import { type OrgContextValue, OrgReactContext } from '@/org/useOrg';
import { mockApi, mockMatchMedia, TEST_ORG, testSession } from '@/test/renderApp';

import { FollowUpActionMenu } from './FollowUpActionMenu';
import { FollowUpsTab } from './FollowUpsTab';
import './register';

vi.mock('@/features/mail/compose/openDraft', async (original) => ({
  ...(await original<typeof import('@/features/mail/compose/openDraft')>()),
  downloadFile: vi.fn(),
  openMailto: vi.fn(),
}));

type Handlers = Parameters<typeof mockApi>[0];
type Json = Record<string, unknown>;

const ORG = '/api/o/exempel';
const DRAFT = `${ORG}/follow-ups/f1/draft`;
const MARK_SENT = `${ORG}/mail/drafts/dr1/mark-sent`;
const OUTLOOK_URL = 'https://outlook.office365.com/owa/?ItemID=AAMk-f1';
const EML_URL = `${ORG}/mail/drafts/dr1/eml`;
const MAILTO = 'mailto:asa.oberg@example.com?subject=Uppf%C3%B6ljning&body=Hej%20%C3%85sa%2C%0D%0A';

const FOLLOW_UP: FollowUp = {
  id: 'f1',
  contact_id: 'p1',
  company_id: null,
  deal_id: null,
  owner_user_id: 'u1',
  kind: 'no_reply',
  attempt_number: 2,
  due_date: '2026-12-03',
  original_due_date: '2026-12-03',
  status: 'open',
  resolution: null,
  resolution_note: null,
  manually_rescheduled: false,
  snooze_count: 0,
  last_signal: null,
  note: null,
  completed_at: null,
  created_at: '2026-11-20T09:00:00Z',
  updated_at: '2026-11-30T09:00:00.123456Z',
};

const LINKED = {
  state: 'connected',
  linked_here: true,
  link_id: 'l1',
  needs_reauth: false,
  sync_enabled: true,
  sync_failing: false,
  account: null,
};
const NOT_CONNECTED = { ...LINKED, state: 'not_connected', linked_here: false, link_id: null };

function outlookResult(extra: Json = {}) {
  return {
    draft_id: 'dr1',
    status: 'created',
    status_reason: null,
    open_method: 'outlook_web',
    url: OUTLOOK_URL,
    reused: false,
    missing: [],
    reconnect: false,
    ...extra,
  };
}

function fallbackResult(method: 'mailto' | 'eml', extra: Json = {}) {
  return {
    draft_id: 'dr1',
    status: 'created',
    status_reason: null,
    open_method: method,
    eml_url: EML_URL,
    mailto_url: MAILTO,
    mailto_reason: null,
    clipboard: {
      subject_line: 'Ämne: Uppföljning',
      body: 'Hej Åsa,',
      recipients: 'asa.oberg@example.com',
      cc: '',
    },
    reused: false,
    missing: [],
    reconnect: false,
    ...extra,
  };
}

function fakeTab() {
  return {
    closed: false,
    opener: window as Window | null,
    location: { href: 'about:blank' },
    close: vi.fn(),
  };
}

function bodyOf(init: RequestInit | undefined) {
  return init?.body ? (JSON.parse(String(init.body)) as Json) : undefined;
}

function posts(fetchMock: ReturnType<typeof mockApi>) {
  return fetchMock.mock.calls
    .filter(([, init]) => init?.method === 'POST')
    .map(([url, init]) => ({ url: String(url), body: bodyOf(init) }));
}

interface Options {
  followUp?: FollowUp;
  draft?: QueueDraftState;
  mailbox?: 'linked' | 'none';
}

function renderMenu(handlers: Handlers, options: Options = {}) {
  const fetchMock = mockApi({
    'GET /api/auth/session': () => Response.json(testSession()),
    [`GET ${ORG}/mail/preferences`]: () => Response.json({ default_open_method: 'outlook_web' }),
    [`GET ${ORG}/mail/account`]: () =>
      Response.json(options.mailbox === 'none' ? NOT_CONNECTED : LINKED),
    ...handlers,
  });
  const client = createQueryClient();
  render(
    <QueryClientProvider client={client}>
      <OrgReactContext.Provider value={TEST_ORG as unknown as OrgContextValue}>
        <ToastProvider>
          <MemoryRouter>
            <FollowUpActionMenu
              followUp={options.followUp ?? FOLLOW_UP}
              name="Åsa Öberg"
              draft={options.draft}
            />
          </MemoryRouter>
        </ToastProvider>
      </OrgReactContext.Provider>
    </QueryClientProvider>,
  );
  return { fetchMock, client };
}

/** The member's mailbox and **Öppna utkast i** are known before the click. */
async function mailStateLoaded(client: QueryClient) {
  await waitFor(() => {
    expect(client.getQueryData(mailAccountKey('exempel'))).toBeDefined();
    expect(client.getQueryData(mailPreferencesKey('exempel'))).toBeDefined();
  });
}

function draftButton() {
  return screen.getByRole('button', { name: 'Öppna utkast' });
}

beforeEach(() => {
  vi.mocked(downloadFile).mockClear();
  vi.mocked(openMailto).mockClear();
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('Öppna utkast with an IMAP mailbox (#126)', () => {
  function imapResult() {
    return {
      ...fallbackResult('mailto'),
      open_method: 'imap_draft',
      kind: 'server_draft_no_link',
    };
  }

  it('says the draft is in Utkast, opens no tab and asks about the send until the first poll', async () => {
    const open = vi.spyOn(window, 'open');
    const { client } = renderMenu(
      {
        [`POST ${DRAFT}`]: () => Response.json(imapResult(), { status: 201 }),
        [`GET ${ORG}/mail/imap`]: () =>
          Response.json({ state: 'connected', needs_reauth: false, account: null }),
      },
      { mailbox: 'none' },
    );
    await mailStateLoaded(client);

    fireEvent.click(draftButton());
    expect(
      await screen.findByText(
        'Utkastet ligger i mappen Utkast i ditt e-postprogram – öppna det där och tryck Skicka',
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Öppna som nytt mejl i stället' })).toHaveAttribute(
      'href',
      MAILTO,
    );
    expect(open).not.toHaveBeenCalled();
    expect(vi.mocked(openMailto)).not.toHaveBeenCalled();
    expect(vi.mocked(downloadFile)).not.toHaveBeenCalled();
    expect(await screen.findByText('Har du skickat mejlet?')).toBeInTheDocument();
  });

  it('only says Klar once the IMAP poll has worked', async () => {
    const { client } = renderMenu(
      {
        [`POST ${DRAFT}`]: () => Response.json(imapResult(), { status: 201 }),
        [`GET ${ORG}/mail/imap`]: () =>
          Response.json({
            state: 'connected',
            needs_reauth: false,
            account: { last_synced_at: '2026-12-01T09:30:00Z' },
          }),
      },
      { mailbox: 'none' },
    );
    await mailStateLoaded(client);

    fireEvent.click(draftButton());
    expect(await screen.findByRole('button', { name: 'Klar' })).toBeInTheDocument();
    expect(screen.queryByText('Har du skickat mejlet?')).not.toBeInTheDocument();
  });
});

describe('Öppna utkast (#92)', () => {
  it('refreshes Utkast öppnat, the timelines and every contact’s waiting drafts (#351)', async () => {
    vi.spyOn(window, 'open').mockReturnValue(fakeTab() as unknown as Window);
    const { client } = renderMenu({
      [`POST ${DRAFT}`]: () => Response.json(outlookResult(), { status: 201 }),
    });
    await mailStateLoaded(client);
    const invalidate = vi.spyOn(client, 'invalidateQueries');

    fireEvent.click(draftButton());
    await screen.findByText('Utkastet öppnades i Outlook. Granska det och tryck Skicka själv.');
    await waitFor(() =>
      expect(invalidate.mock.calls.map(([filters]) => filters?.queryKey)).toEqual(
        expect.arrayContaining([
          // Följ upp idag: "Utkast öppnat" on the row.
          ['org', 'exempel', 'follow-ups'],
          ['org', 'exempel', 'timeline'],
          ['org', 'exempel', 'record-emails'],
          // The contact page's **Utkast – ej skickat ännu**, whichever contact it is.
          ['org', 'exempel', 'mail', 'drafts'],
        ]),
      ),
    );
  });

  it('opens the Outlook draft in the tab opened by the click', async () => {
    const tab = fakeTab();
    const open = vi.spyOn(window, 'open').mockReturnValue(tab as unknown as Window);
    const { fetchMock, client } = renderMenu({
      [`POST ${DRAFT}`]: () => Response.json(outlookResult(), { status: 201 }),
    });
    await mailStateLoaded(client);

    fireEvent.click(draftButton());
    // In the click itself, before the server answers: the popup blocker allows it.
    expect(open).toHaveBeenCalledWith('about:blank', '_blank');

    expect(
      await screen.findByText('Utkastet öppnades i Outlook. Granska det och tryck Skicka själv.'),
    ).toBeInTheDocument();
    expect(tab.location.href).toBe(OUTLOOK_URL);
    expect(tab.opener).toBeNull();
    expect(tab.close).not.toHaveBeenCalled();
    expect(posts(fetchMock)).toEqual([{ url: DRAFT, body: { open_anyway: false } }]);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    // Prepared, never sent (R1).
    expect(screen.queryByText(/skickat|skickade/i)).not.toBeInTheDocument();
  });

  it('says when an earlier draft was reopened, and prepares one draft on a double click', async () => {
    vi.spyOn(window, 'open').mockReturnValue(fakeTab() as unknown as Window);
    const { fetchMock, client } = renderMenu({
      [`POST ${DRAFT}`]: () => Response.json(outlookResult({ reused: true })),
    });
    await mailStateLoaded(client);

    fireEvent.click(draftButton());
    fireEvent.click(draftButton());
    expect(
      await screen.findByText(
        'Ditt utkast öppnades igen i Outlook. Granska det och tryck Skicka själv.',
      ),
    ).toBeInTheDocument();
    expect(posts(fetchMock)).toHaveLength(1);
  });

  it('offers a link when the browser blocked the tab', async () => {
    vi.spyOn(window, 'open').mockReturnValue(null);
    const { client } = renderMenu({ [`POST ${DRAFT}`]: () => Response.json(outlookResult()) });
    await mailStateLoaded(client);

    fireEvent.click(draftButton());
    const dialog = await screen.findByRole('dialog', { name: 'Utkast för uppföljningen' });
    const link = within(dialog).getByRole('link', { name: 'Öppna utkastet i Outlook' });
    expect(link).toHaveAttribute('href', OUTLOOK_URL);
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Klar' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('without a mailbox opens the mailto link and asks before marking it sent', async () => {
    const open = vi.spyOn(window, 'open');
    const { fetchMock, client } = renderMenu(
      {
        [`POST ${DRAFT}`]: () => Response.json(fallbackResult('mailto')),
        [`POST ${MARK_SENT}`]: () => Response.json({ draft: { id: 'dr1', status: 'sent' } }),
      },
      { mailbox: 'none' },
    );
    await mailStateLoaded(client);

    fireEvent.click(draftButton());
    const dialog = await screen.findByRole('dialog', { name: 'Utkast för uppföljningen' });
    expect(open).not.toHaveBeenCalled();
    expect(openMailto).toHaveBeenCalledWith(MAILTO);
    expect(
      within(dialog).getByText('Utkastet öppnas i ditt e-postprogram. Granska och skicka själv.'),
    ).toBeInTheDocument();
    // Nothing says "skickat" before the member answers.
    expect(within(dialog).queryByText(/Markerat som skickat/)).not.toBeInTheDocument();
    expect(within(dialog).getByText('Har du skickat mejlet?')).toBeInTheDocument();

    fireEvent.click(within(dialog).getByRole('button', { name: 'Ja, markera som skickat' }));
    expect(
      await within(dialog).findByText('Markerat som skickat. Kontakten är nu kontaktad.'),
    ).toBeInTheDocument();
    expect(posts(fetchMock).map((call) => call.url)).toEqual([DRAFT, MARK_SENT]);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Klar' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  describe('Gmail (#124)', () => {
    const GMAIL_URL =
      'https://mail.google.com/mail/?view=cm&authuser=anna.berg%40example.com&to=asa.oberg%40example.com&su=Uppf%C3%B6ljning&body=Hej%20%C3%85sa%2C';
    const gmailHandlers = (extra: Json = {}): Handlers => ({
      [`GET ${ORG}/mail/preferences`]: () => Response.json({ default_open_method: 'gmail' }),
      [`POST ${DRAFT}`]: () =>
        Response.json(
          fallbackResult('mailto', {
            open_method: 'gmail',
            gmail_url: GMAIL_URL,
            gmail_body_in_url: true,
            ...extra,
          }),
        ),
      [`POST ${MARK_SENT}`]: () => Response.json({ draft: { id: 'dr1', status: 'sent' } }),
    });

    it('reads Öppna i Gmail, opens the compose window and asks Har du skickat mejlet?', async () => {
      const tab = fakeTab();
      const open = vi.spyOn(window, 'open').mockReturnValue(tab as unknown as Window);
      const { fetchMock, client } = renderMenu(gmailHandlers(), { mailbox: 'none' });
      await mailStateLoaded(client);

      const button = await screen.findByRole('button', { name: 'Öppna i Gmail' });
      fireEvent.click(button);
      // The tab is opened in the click, though no Outlook mailbox is connected.
      expect(open).toHaveBeenCalledWith('about:blank', '_blank');

      const dialog = await screen.findByRole('dialog', { name: 'Utkast för uppföljningen' });
      expect(tab.location.href).toBe(GMAIL_URL);
      expect(tab.opener).toBeNull();
      expect(openMailto).not.toHaveBeenCalled();
      expect(downloadFile).not.toHaveBeenCalled();
      expect(
        within(dialog).getByText(
          'Utkastet är öppnat i Gmail i en ny flik. Granska det och tryck Skicka själv.',
        ),
      ).toBeInTheDocument();
      // Not counted as sent until the member says so.
      expect(within(dialog).queryByText(/Markerat som skickat/)).not.toBeInTheDocument();
      expect(within(dialog).getByText('Har du skickat mejlet?')).toBeInTheDocument();

      fireEvent.click(within(dialog).getByRole('button', { name: 'Ja, markera som skickat' }));
      expect(
        await within(dialog).findByText('Markerat som skickat. Kontakten är nu kontaktad.'),
      ).toBeInTheDocument();
      // "Ja" is the manual send logging: mark-sent starts the follow-up timer (#81, #88).
      expect(posts(fetchMock).map((call) => call.url)).toEqual([DRAFT, MARK_SENT]);
    });

    it('Inte än keeps the item open and records nothing', async () => {
      vi.spyOn(window, 'open').mockReturnValue(fakeTab() as unknown as Window);
      const { fetchMock, client } = renderMenu(gmailHandlers(), { mailbox: 'none' });
      await mailStateLoaded(client);

      fireEvent.click(await screen.findByRole('button', { name: 'Öppna i Gmail' }));
      const dialog = await screen.findByRole('dialog', { name: 'Utkast för uppföljningen' });
      fireEvent.click(within(dialog).getByRole('button', { name: 'Inte än' }));
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      expect(posts(fetchMock).map((call) => call.url)).toEqual([DRAFT]);
      expect(screen.getByRole('button', { name: 'Öppna i Gmail' })).toBeEnabled();
    });

    it('copies a text too long for the link and says to paste it', async () => {
      const writeText = vi.fn().mockResolvedValue(undefined);
      vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
      vi.spyOn(window, 'open').mockReturnValue(fakeTab() as unknown as Window);
      const { client } = renderMenu(gmailHandlers({ gmail_body_in_url: false }), {
        mailbox: 'none',
      });
      await mailStateLoaded(client);

      fireEvent.click(await screen.findByRole('button', { name: 'Öppna i Gmail' }));
      expect(
        await screen.findByText('Texten är kopierad – klistra in den i mejlet'),
      ).toBeInTheDocument();
      expect(writeText).toHaveBeenCalledWith('Hej Åsa,');
      const dialog = screen.getByRole('dialog', { name: 'Utkast för uppföljningen' });
      expect(
        within(dialog).getByText(
          'Texten fick inte plats i länken. Klistra in den i mejlet i Gmail.',
        ),
      ).toBeInTheDocument();
      expect(within(dialog).getByText('Har du skickat mejlet?')).toBeInTheDocument();
    });

    it('names the recipients and the subject that did not fit in the link either', async () => {
      vi.stubGlobal('navigator', {
        ...navigator,
        clipboard: { writeText: vi.fn().mockResolvedValue(undefined) },
      });
      vi.spyOn(window, 'open').mockReturnValue(fakeTab() as unknown as Window);
      const { client } = renderMenu(
        gmailHandlers({
          gmail_body_in_url: false,
          gmail_subject_in_url: false,
          gmail_missing_recipients: ['bo.ek@example.com', 'cia.lind@example.com'],
        }),
        { mailbox: 'none' },
      );
      await mailStateLoaded(client);

      fireEvent.click(await screen.findByRole('button', { name: 'Öppna i Gmail' }));
      const dialog = await screen.findByRole('dialog', { name: 'Utkast för uppföljningen' });
      expect(
        await within(dialog).findByText(
          'Alla mottagare fick inte plats i länken. Lägg till dem själv i Gmail: bo.ek@example.com, cia.lind@example.com',
        ),
      ).toBeInTheDocument();
      expect(
        within(dialog).getByText(
          'Ämnet fick inte plats i länken. Skriv in det själv i Gmail: Uppföljning',
        ),
      ).toBeInTheDocument();
    });

    it('offers a link to Gmail when the browser blocked the tab', async () => {
      vi.spyOn(window, 'open').mockReturnValue(null);
      const { client } = renderMenu(gmailHandlers(), { mailbox: 'none' });
      await mailStateLoaded(client);

      fireEvent.click(await screen.findByRole('button', { name: 'Öppna i Gmail' }));
      const dialog = await screen.findByRole('dialog', { name: 'Utkast för uppföljningen' });
      const link = within(dialog).getByRole('link', { name: 'Öppna utkastet i Gmail' });
      expect(link).toHaveAttribute('href', GMAIL_URL);
      expect(link).toHaveAttribute('target', '_blank');
    });
  });

  it('downloads the .eml when the text is too long for mailto, and copies the text', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
    const { fetchMock, client } = renderMenu(
      {
        [`POST ${DRAFT}`]: () =>
          Response.json(fallbackResult('mailto', { mailto_url: null, mailto_reason: 'too_long' })),
      },
      { mailbox: 'none' },
    );
    await mailStateLoaded(client);

    fireEvent.click(draftButton());
    const dialog = await screen.findByRole('dialog', { name: 'Utkast för uppföljningen' });
    expect(downloadFile).toHaveBeenCalledWith(EML_URL);
    expect(openMailto).not.toHaveBeenCalled();
    expect(
      within(dialog).getByText(
        'Utkastet har laddats ner. Öppna filen i Outlook, granska och skicka själv.',
      ),
    ).toBeInTheDocument();

    fireEvent.click(within(dialog).getByRole('button', { name: 'Kopiera text' }));
    expect(await screen.findByText('Kopierat')).toBeInTheDocument();
    expect(writeText).toHaveBeenCalledWith('Ämne: Uppföljning\n\nHej Åsa,');

    fireEvent.click(within(dialog).getByRole('button', { name: 'Inte än' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(posts(fetchMock).map((call) => call.url)).toEqual([DRAFT]);
  });

  it('asks about missing values and opens anyway on request', async () => {
    const first = fakeTab();
    const second = fakeTab();
    const open = vi
      .spyOn(window, 'open')
      .mockReturnValueOnce(first as unknown as Window)
      .mockReturnValueOnce(second as unknown as Window);
    const { fetchMock, client } = renderMenu({
      [`POST ${DRAFT}`]: (init) =>
        bodyOf(init)?.open_anyway
          ? Response.json(outlookResult({ missing: ['företag', 'förnamn'] }))
          : Response.json(
              { error: { code: 'missing_values', missing: ['företag', 'förnamn'] } },
              { status: 409 },
            ),
    });
    await mailStateLoaded(client);

    fireEvent.click(draftButton());
    const question = await screen.findByRole('alertdialog', { name: 'Utkast för uppföljningen' });
    expect(
      within(question).getByText('Saknar värde: företag, förnamn. Öppna ändå?'),
    ).toBeInTheDocument();
    expect(first.close).toHaveBeenCalled();

    fireEvent.click(within(question).getByRole('button', { name: 'Öppna ändå' }));
    expect(open).toHaveBeenCalledTimes(2);
    await waitFor(() => expect(second.location.href).toBe(OUTLOOK_URL));
    expect(posts(fetchMock).map((call) => call.body)).toEqual([
      { open_anyway: false },
      { open_anyway: true },
    ]);
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
  });

  it('cancels at the missing values question without a second request', async () => {
    vi.spyOn(window, 'open').mockReturnValue(fakeTab() as unknown as Window);
    const { fetchMock, client } = renderMenu({
      [`POST ${DRAFT}`]: () =>
        Response.json({ error: { code: 'missing_values', missing: ['företag'] } }, { status: 409 }),
    });
    await mailStateLoaded(client);

    fireEvent.click(draftButton());
    const question = await screen.findByRole('alertdialog');
    expect(within(question).getByText('Saknar värde: företag. Öppna ändå?')).toBeInTheDocument();
    fireEvent.click(within(question).getByRole('button', { name: 'Avbryt' }));
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    expect(posts(fetchMock)).toHaveLength(1);
  });

  it('says the Outlook connection expired and continues with the mail program', async () => {
    const tab = fakeTab();
    vi.spyOn(window, 'open').mockReturnValue(tab as unknown as Window);
    const { client } = renderMenu({
      [`POST ${DRAFT}`]: () => Response.json(fallbackResult('eml', { reconnect: true })),
    });
    await mailStateLoaded(client);

    fireEvent.click(draftButton());
    const dialog = await screen.findByRole('dialog', { name: 'Utkast för uppföljningen' });
    expect(
      within(dialog).getByText(
        'Din Outlook-anslutning har gått ut. Anslut igen eller fortsätt med ditt e-postprogram.',
      ),
    ).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: 'Anslut igen' })).toBeInTheDocument();
    // The tab opened for Outlook is not left behind empty.
    expect(tab.close).toHaveBeenCalled();
    expect(downloadFile).toHaveBeenCalledWith(EML_URL);
    expect(within(dialog).getByText('Har du skickat mejlet?')).toBeInTheDocument();
  });

  it.each([
    ['no_email', 'Kontakten saknar e-postadress'],
    ['no_contact', 'Affären saknar kontaktperson'],
    ['do_not_contact', 'Kontakten är markerad Kontakta inte'],
  ] as const)('is disabled with a tooltip when %s', async (reason, text) => {
    const open = vi.spyOn(window, 'open');
    const { fetchMock } = renderMenu({}, { draft: { available: false, reason } });

    const button = draftButton();
    expect(button).toHaveAttribute('aria-disabled', 'true');
    expect(button).toHaveAttribute('title', text);
    expect(button).toHaveAccessibleDescription(text);

    fireEvent.click(button);
    fireEvent.keyDown(screen.getByRole('group', { name: /Åsa Öberg/ }), { key: 'o' });
    expect(await screen.findAllByText(text)).toHaveLength(3); // description and two toasts
    expect(open).not.toHaveBeenCalled();
    expect(posts(fetchMock)).toEqual([]);
  });

  it('shows the reason the server gives, e.g. a contact without an email address', async () => {
    vi.spyOn(window, 'open').mockReturnValue(fakeTab() as unknown as Window);
    const { client } = renderMenu({
      [`POST ${DRAFT}`]: () => Response.json({ error: { code: 'no_email' } }, { status: 422 }),
    });
    await mailStateLoaded(client);

    fireEvent.click(draftButton());
    expect(await screen.findByText('Kontakten saknar e-postadress')).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it.each([
    ['follow_up_state', 409, 'Uppföljningen är inte längre öppen. Listan har uppdaterats.'],
    ['draft_in_progress', 409, 'Utkastet förbereds redan. Vänta en stund och försök igen.'],
    ['mailbox_unavailable', 504, 'Det gick inte att förbereda utkastet. Försök igen.'],
  ] as const)('explains %s and closes the unused tab', async (code, status, text) => {
    const tab = fakeTab();
    vi.spyOn(window, 'open').mockReturnValue(tab as unknown as Window);
    const { client } = renderMenu({
      [`POST ${DRAFT}`]: () => Response.json({ error: { code } }, { status }),
    });
    await mailStateLoaded(client);

    fireEvent.click(draftButton());
    expect(await screen.findByText(text)).toBeInTheDocument();
    expect(tab.close).toHaveBeenCalled();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('opens the draft with the o key on the action menu', async () => {
    const tab = fakeTab();
    const open = vi.spyOn(window, 'open').mockReturnValue(tab as unknown as Window);
    const { fetchMock, client } = renderMenu({
      [`POST ${DRAFT}`]: () => Response.json(outlookResult()),
    });
    await mailStateLoaded(client);

    fireEvent.keyDown(screen.getByRole('group', { name: /Åsa Öberg/ }), { key: 'o' });
    expect(open).toHaveBeenCalledWith('about:blank', '_blank');
    await waitFor(() => expect(tab.location.href).toBe(OUTLOOK_URL));
    expect(posts(fetchMock)).toEqual([{ url: DRAFT, body: { open_anyway: false } }]);
  });

  it('is not offered on a final review', () => {
    renderMenu({}, { followUp: { ...FOLLOW_UP, kind: 'final_review', attempt_number: null } });
    expect(screen.queryByRole('button', { name: 'Öppna utkast' })).not.toBeInTheDocument();
  });

  it('is hidden from members who cannot edit records', () => {
    mockApi({ 'GET /api/auth/session': () => Response.json(testSession()) });
    render(
      <QueryClientProvider client={createQueryClient()}>
        <OrgReactContext.Provider
          value={
            {
              ...TEST_ORG,
              membership: { role: 'read_only', title: null },
              permissions: TEST_ORG.permissions.filter((p) => p !== 'records.write'),
            } as unknown as OrgContextValue
          }
        >
          <ToastProvider>
            <FollowUpActionMenu followUp={FOLLOW_UP} name="Åsa Öberg" />
          </ToastProvider>
        </OrgReactContext.Provider>
      </QueryClientProvider>,
    );
    expect(screen.queryByRole('button', { name: 'Öppna utkast' })).not.toBeInTheDocument();
  });
});

describe('Öppna utkast on the Uppföljning tab', () => {
  function renderTab(record: Record<string, unknown>) {
    const fetchMock = mockApi({
      'GET /api/auth/session': () => Response.json(testSession()),
      [`GET ${ORG}/mail/preferences`]: () => Response.json({ default_open_method: 'outlook_web' }),
      [`GET ${ORG}/mail/account`]: () => Response.json(LINKED),
      [`GET ${ORG}/follow-ups`]: () => Response.json({ follow_ups: [FOLLOW_UP] }),
      [`POST ${DRAFT}`]: () => Response.json(outlookResult()),
    });
    render(
      <QueryClientProvider client={createQueryClient()}>
        <OrgReactContext.Provider value={TEST_ORG as unknown as OrgContextValue}>
          <ToastProvider>
            <MemoryRouter>
              <FollowUpsTab
                entity="person"
                record={{ id: 'p1', name: 'Åsa Öberg', deleted_at: null, ...record } as RecordRow}
              />
            </MemoryRouter>
          </ToastProvider>
        </OrgReactContext.Provider>
      </QueryClientProvider>,
    );
    return fetchMock;
  }

  it('opens the draft of a follow-up from the contact page', async () => {
    const tab = fakeTab();
    vi.spyOn(window, 'open').mockReturnValue(tab as unknown as Window);
    const fetchMock = renderTab({ do_not_contact: false });

    fireEvent.click(await screen.findByRole('button', { name: 'Öppna utkast' }));
    await waitFor(() => expect(tab.location.href).toBe(OUTLOOK_URL));
    expect(posts(fetchMock)).toEqual([{ url: DRAFT, body: { open_anyway: false } }]);
  });

  it('is disabled for a contact marked Kontakta inte', async () => {
    const fetchMock = renderTab({ do_not_contact: true });

    const button = await screen.findByRole('button', { name: 'Öppna utkast' });
    expect(button).toHaveAttribute('aria-disabled', 'true');
    expect(button).toHaveAttribute('title', 'Kontakten är markerad Kontakta inte');
    fireEvent.click(button);
    expect(posts(fetchMock)).toEqual([]);
  });
});

describe('the draft on the timeline', () => {
  it('says a draft was opened, never that it was sent', async () => {
    const anna = { type: 'user', user_id: 'u1', name: 'Anna Berg', inactive: false };
    const entry = (id: string, payload: Json) =>
      ({
        kind: 'follow_up',
        id,
        occurred_at: '2026-12-02T10:00:00Z',
        actor: anna,
        source: 'ui',
        payload,
      }) as unknown as TimelineItemData;
    mockApi({
      'GET /api/auth/session': () => Response.json(testSession()),
      'GET /api/o/exempel/meta/entities': () => Response.json({ entities: [] }),
      [`GET ${ORG}/timeline/person/p1?limit=50`]: () =>
        Response.json({
          items: [
            entry('e2', { event: 'draft_opened', attempt: 2 }),
            entry('e1', { event: 'draft_opened', attempt: null }),
          ],
          next_cursor: null,
          users: {},
        }),
    });
    render(
      <QueryClientProvider client={createQueryClient()}>
        <OrgReactContext.Provider value={TEST_ORG as unknown as OrgContextValue}>
          <RecordTimeline
            entityType="person"
            entityId="p1"
            now={new Date('2026-12-02T15:00:00Z')}
          />
        </OrgReactContext.Provider>
      </QueryClientProvider>,
    );

    expect(
      await screen.findByText(/Anna Berg öppnade ett utkast för uppföljning 2/),
    ).toBeInTheDocument();
    expect(screen.getByText(/Anna Berg öppnade ett utkast för uppföljningen/)).toBeInTheDocument();
    expect(screen.queryByText(/skickat|skickade/i)).not.toBeInTheDocument();
  });
});

describe('Öppna utkast on a phone (#132)', () => {
  beforeEach(() => {
    mockMatchMedia(true);
  });

  it('copies the body and opens a short mailto link when the text is too long', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
    const { fetchMock, client } = renderMenu(
      {
        [`POST ${DRAFT}`]: () =>
          Response.json(fallbackResult('mailto', { mailto_url: null, mailto_reason: 'too_long' })),
      },
      { mailbox: 'none' },
    );
    await mailStateLoaded(client);

    fireEvent.click(draftButton());
    const dialog = await screen.findByRole('dialog', { name: 'Utkast för uppföljningen' });
    // A phone cannot open an .eml as a draft: nothing is downloaded.
    expect(downloadFile).not.toHaveBeenCalled();
    expect(openMailto).not.toHaveBeenCalled();
    expect(within(dialog).getByText(/Texten är för lång för en e-postlänk/)).toBeInTheDocument();
    expect(within(dialog).queryByRole('button', { name: /eml/i })).not.toBeInTheDocument();

    // The recipient and the subject, å/ä/ö intact; the body is pasted.
    const link = within(dialog).getByRole('link', { name: 'Öppna e-post' });
    const href = link.getAttribute('href') ?? '';
    expect(href).toBe('mailto:asa.oberg@example.com?subject=Uppf%C3%B6ljning&body=');
    expect(decodeURIComponent(href)).toContain('subject=Uppföljning');

    fireEvent.click(within(dialog).getByRole('button', { name: 'Kopiera text' }));
    expect(
      await screen.findByText('Texten är kopierad – klistra in den i mejlet'),
    ).toBeInTheDocument();
    expect(writeText).toHaveBeenCalledWith('Hej Åsa,');
    // Prepared, never sent (R1): the only request is the draft itself.
    expect(posts(fetchMock).map((call) => call.url)).toEqual([DRAFT]);
  });

  it('opens the mailto link instead of downloading an .eml', async () => {
    const { client } = renderMenu(
      { [`POST ${DRAFT}`]: () => Response.json(fallbackResult('eml')) },
      { mailbox: 'none' },
    );
    await mailStateLoaded(client);

    fireEvent.click(draftButton());
    await screen.findByRole('dialog', { name: 'Utkast för uppföljningen' });
    expect(openMailto).toHaveBeenCalledWith(MAILTO);
    expect(downloadFile).not.toHaveBeenCalled();
  });
});
