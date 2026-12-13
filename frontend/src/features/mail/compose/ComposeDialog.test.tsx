import { type QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { useState } from 'react';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ToastProvider } from '@/components/toast/Toast';
import sv from '@/i18n/locales/sv.json';
import { createQueryClient } from '@/lib/queryClient';
import { OrgReactContext, type OrgContextValue } from '@/org/useOrg';
import { mockApi, TEST_ORG } from '@/test/renderApp';

import type { ComposeContext } from './api';
import { ComposeDialog, defaultTemplate } from './ComposeDialog';
import { ComposeDialogHost } from './ComposeHost';
import { downloadFile, openMailto } from './openDraft';
import { closeComposeDialog, openComposeDialog } from './store';

vi.mock('./openDraft', async (original) => ({
  ...(await original<typeof import('./openDraft')>()),
  downloadFile: vi.fn(),
  openMailto: vi.fn(),
}));

const BASE = '/api/o/exempel';
const DRAFT_URL = 'https://outlook.office365.com/owa/?ItemID=AAMk-1';

function context(extra: Partial<ComposeContext> = {}): ComposeContext {
  return {
    contact: {
      id: 'p1',
      name: 'Åsa Öberg',
      preferred_language: 'sv',
      do_not_contact: false,
      emails: ['asa.oberg@example.com', 'asa@privat.example'],
      company: { id: 'c1', name: 'Ängsbacka AB' },
    },
    colleagues: [{ id: 'p2', name: 'Bertil Bok', email: 'bertil.bok@example.com' }],
    deals: [{ id: 'd1', name: 'Sponsring 2027' }],
    mailbox: { state: 'linked', email_address: 'anna.berg@example.com', detects_sent: false },
    recent_drafts: [],
    default_open_method: 'outlook_web',
    ...extra,
  };
}

function template(id: string, name: string, extra: Record<string, unknown> = {}) {
  return {
    id,
    name,
    purpose: 'outreach',
    attempt_number: null,
    language: 'sv',
    subject: `${name} {kontakt.fornamn}`,
    body: `Hej {kontakt.fornamn},\n\n${name}`,
    is_default: false,
    created_at: '2026-11-30T10:00:00Z',
    updated_at: '2026-11-30T10:00:00Z',
    updated_by_user_id: null,
    deleted_at: null,
    ...extra,
  };
}

const TEMPLATES = [
  template('t-en', 'First contact', { language: 'en', is_default: true }),
  template('t-sv', 'Första kontakt', { is_default: true }),
  template('t-2', 'Påminnelse'),
];

type Json = Record<string, unknown>;

/** The API the dialog talks to; `drafts` collects every draft request. */
function api(
  options: {
    context?: ComposeContext;
    missing?: string[];
    draft?: (body: Json) => Response;
  } = {},
) {
  const drafts: Json[] = [];
  const previews: Json[] = [];
  const fetch = mockApi({
    [`GET ${BASE}/mail/compose/p1`]: () => Response.json(options.context ?? context()),
    [`GET ${BASE}/email-templates`]: () => Response.json({ templates: TEMPLATES }),
    [`POST ${BASE}/email-templates/preview`]: (init) => {
      const body = JSON.parse(String(init?.body)) as { subject: string; body: string };
      previews.push(body);
      return Response.json({
        subject: body.subject.replace('{kontakt.fornamn}', 'Åsa'),
        body_text: body.body.replace('{kontakt.fornamn}', 'Åsa'),
        body_html: '',
        missing: options.missing ?? [],
        unknown: [],
      });
    },
    [`POST ${BASE}/mail/drafts`]: (init) => {
      const body = JSON.parse(String(init?.body)) as Json;
      drafts.push(body);
      if (options.draft) return options.draft(body);
      if (body.open_method === 'outlook_web') {
        return Response.json(
          {
            draft_id: body.draft_id,
            status: 'created',
            open_method: 'outlook_web',
            url: DRAFT_URL,
          },
          { status: 201 },
        );
      }
      return Response.json(
        {
          draft_id: body.draft_id,
          status: 'created',
          open_method: body.open_method,
          eml_url: `${BASE}/mail/drafts/${String(body.draft_id)}/eml`,
          mailto_url: 'mailto:asa.oberg@example.com?subject=Hej&body=Hej',
          mailto_reason: null,
          clipboard: {
            subject_line: `Ämne: ${String(body.subject)}`,
            body: body.body_text,
            recipients: 'asa.oberg@example.com',
            cc: (body.cc as string[]).join(', '),
          },
        },
        { status: 201 },
      );
    },
  });
  return { fetch, drafts, previews };
}

function Providers({ children, client }: { children: React.ReactNode; client?: QueryClient }) {
  const [queryClient] = useState(() => client ?? createQueryClient());
  return (
    <QueryClientProvider client={queryClient}>
      <OrgReactContext.Provider value={TEST_ORG as unknown as OrgContextValue}>
        <ToastProvider>
          <MemoryRouter>{children}</MemoryRouter>
        </ToastProvider>
      </OrgReactContext.Provider>
    </QueryClientProvider>
  );
}

function renderDialog(
  props: Partial<Parameters<typeof ComposeDialog>[0]> = {},
  client?: QueryClient,
) {
  const onClose = vi.fn();
  render(
    <Providers client={client}>
      <ComposeDialog contactId="p1" onClose={onClose} {...props} />
    </Providers>,
  );
  return onClose;
}

function fakeTab() {
  return { closed: false, opener: window, location: { href: 'about:blank' }, close: vi.fn() };
}

/** The dialog, once the template has been rendered into the subject. */
async function ready(subject = 'Första kontakt Åsa') {
  await waitFor(() => expect(screen.getByLabelText('Ämne')).toHaveValue(subject));
  return screen.getByRole('dialog', { name: 'Nytt e-postutkast' });
}

async function chooseFallback(name: string | RegExp) {
  fireEvent.click(screen.getByRole('button', { name: 'Andra sätt att öppna' }));
  fireEvent.click(await screen.findByRole('menuitem', { name }));
}

beforeEach(() => {
  vi.mocked(downloadFile).mockClear();
  vi.mocked(openMailto).mockClear();
});

afterEach(() => {
  act(() => closeComposeDialog());
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('ComposeDialog (#75)', () => {
  it('prefills from the default template and opens the Outlook draft in the pre-opened tab', async () => {
    const { drafts, previews } = api();
    const tab = fakeTab();
    const open = vi.spyOn(window, 'open').mockReturnValue(tab as unknown as Window);
    renderDialog();
    await ready();

    expect(screen.getByText('anna.berg@example.com')).toBeInTheDocument();
    expect(screen.getByLabelText('Till')).toHaveValue('asa.oberg@example.com');
    expect(screen.getByLabelText('Mall')).toHaveValue('t-sv');
    expect(screen.getByLabelText('Meddelande')).toHaveValue('Hej Åsa,\n\nFörsta kontakt');
    expect(previews[0]).toMatchObject({ contact_id: 'p1', deal_id: null });
    expect(
      screen.getByText('Utkastet skapas i din Outlook. Du granskar och trycker Skicka själv.'),
    ).toBeInTheDocument();
    expect(screen.getByText('Din Outlook-signatur läggs inte till automatiskt.')).toBeVisible();
    expect(screen.getByText('Utkast som skapas här syns för alla i organisationen.')).toBeVisible();

    fireEvent.change(screen.getByLabelText('Till'), { target: { value: 'asa@privat.example' } });
    fireEvent.click(screen.getByRole('checkbox', { name: /Bertil Bok/ }));
    fireEvent.change(screen.getByLabelText('Koppla till affär'), { target: { value: 'd1' } });
    await waitFor(() => expect(previews.at(-1)).toMatchObject({ deal_id: 'd1' }));
    fireEvent.change(screen.getByLabelText('Meddelande'), { target: { value: 'Hej Åsa!' } });
    fireEvent.click(screen.getByRole('button', { name: 'Skapa utkast i Outlook' }));

    // The tab is opened in the click itself, before the API answers.
    expect(open).toHaveBeenCalledWith('about:blank', '_blank');
    expect(await screen.findByText('Utkastet har skapats i Outlook')).toBeInTheDocument();
    expect(tab.location.href).toBe(DRAFT_URL);
    expect(tab.opener).toBeNull();
    expect(screen.getByRole('link', { name: 'Öppna igen' })).toHaveAttribute('href', DRAFT_URL);
    expect(drafts).toHaveLength(1);
    expect(drafts[0]).toMatchObject({
      contact_id: 'p1',
      to: ['asa@privat.example'],
      cc: ['bertil.bok@example.com'],
      subject: 'Första kontakt Åsa',
      body_text: 'Hej Åsa!',
      template_id: 't-sv',
      deal_id: 'd1',
      open_method: 'outlook_web',
    });
    expect(String(drafts[0]?.draft_id)).toMatch(/^[0-9a-f-]{36}$/);
  });

  it('offers a link when the browser blocked the new tab', async () => {
    api();
    vi.spyOn(window, 'open').mockReturnValue(null);
    renderDialog();
    await ready();
    fireEvent.click(screen.getByRole('button', { name: 'Skapa utkast i Outlook' }));

    const link = await screen.findByRole('link', { name: 'Öppna utkastet i Outlook' });
    expect(link).toHaveAttribute('href', DRAFT_URL);
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  });

  it('uses the template in the contact’s language, or the one passed in', async () => {
    const english = context();
    english.contact.preferred_language = 'en';
    api({ context: english });
    renderDialog();
    await ready('First contact Åsa');
    expect(screen.getByLabelText('Mall')).toHaveValue('t-en');

    expect(defaultTemplate(TEMPLATES as never, 'sv')?.id).toBe('t-sv');
    expect(defaultTemplate(TEMPLATES as never, 'fi')?.id).toBe('t-en');
    expect(defaultTemplate([], 'sv')).toBeUndefined();
  });

  it('starts from the template a caller passes in and the deal it was opened from', async () => {
    const { previews } = api();
    renderDialog({ templateId: 't-2', dealId: 'd1' });
    await ready('Påminnelse Åsa');
    expect(screen.getByLabelText('Mall')).toHaveValue('t-2');
    expect(screen.getByLabelText('Koppla till affär')).toHaveValue('d1');
    expect(previews[0]).toMatchObject({ deal_id: 'd1' });
  });

  it('asks before a template replaces an edited text', async () => {
    api();
    renderDialog();
    await ready();
    fireEvent.change(screen.getByLabelText('Meddelande'), { target: { value: 'Min egen text' } });
    fireEvent.change(screen.getByLabelText('Mall'), { target: { value: 't-2' } });

    const question = await screen.findByRole('alertdialog', {
      name: 'Ersätt din text med mallen?',
    });
    fireEvent.click(within(question).getByRole('button', { name: 'Behåll min text' }));
    expect(screen.getByLabelText('Meddelande')).toHaveValue('Min egen text');
    expect(screen.getByLabelText('Mall')).toHaveValue('t-sv');

    fireEvent.change(screen.getByLabelText('Mall'), { target: { value: 't-2' } });
    fireEvent.click(await screen.findByRole('button', { name: 'Ersätt' }));
    await waitFor(() => expect(screen.getByLabelText('Ämne')).toHaveValue('Påminnelse Åsa'));
    expect(screen.getByLabelText('Meddelande')).toHaveValue('Hej Åsa,\n\nPåminnelse');
  });

  it('points out a variable the contact has no value for', async () => {
    api({ missing: ['kontakt.titel'] });
    renderDialog();
    await ready();
    expect(
      screen.getByText('{kontakt.titel} saknas för kontakten – kontrollera texten'),
    ).toBeInTheDocument();
  });

  it('warns when another member prepared a draft for the contact this week', async () => {
    api({
      context: context({
        recent_drafts: [
          {
            id: 'x1',
            user_name: 'Bo Ek',
            status: 'created',
            created_at: new Date(Date.now() - 2 * 24 * 3_600_000).toISOString(),
          },
        ],
      }),
    });
    renderDialog();
    await ready();
    expect(
      screen.getByText('Bo Ek skapade ett utkast till den här kontakten i förrgår.'),
    ).toBeInTheDocument();
  });

  it('disables everything for a contact without an address', async () => {
    const noEmail = context({ colleagues: [] });
    noEmail.contact.emails = [];
    api({ context: noEmail });
    renderDialog();
    await ready();
    expect(screen.getByText('Kontakten saknar e-postadress')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Skapa utkast i Outlook' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Andra sätt att öppna' })).toBeDisabled();
  });

  it('asks for a reason before writing to a contact marked Kontakta inte', async () => {
    const flagged = context();
    flagged.contact.do_not_contact = true;
    const { drafts } = api({ context: flagged });
    renderDialog();
    await ready();
    expect(
      screen.getByText('Personen har invänt mot att bli kontaktad. Skapa utkast ändå?'),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Skapa utkast i Outlook' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Andra sätt att öppna' })).toBeDisabled();

    fireEvent.change(screen.getByLabelText('Anledning'), {
      target: { value: '  Svar på personens egen fråga ' },
    });
    await chooseFallback(/Ladda ner som utkast \(\.eml\)/);
    expect(await screen.findByText(/Utkastet har laddats ner/)).toBeInTheDocument();
    expect(drafts[0]).toMatchObject({
      open_method: 'eml',
      override_reason: 'Svar på personens egen fråga',
    });
  });

  it('says so when the address is suppressed after an erasure', async () => {
    api({
      draft: () => Response.json({ error: { code: 'email_suppressed' } }, { status: 409 }),
    });
    renderDialog();
    await ready();
    await chooseFallback(/Ladda ner som utkast \(\.eml\)/);
    expect(
      await screen.findByText('Adressen är spärrad efter en GDPR-radering.'),
    ).toBeInTheDocument();
  });

  it('warns when {integritetslänk} has no URL', async () => {
    api({ missing: ['integritetslänk'] });
    renderDialog();
    await ready();
    expect(
      await screen.findByText(
        'Ingen länk till integritetsmeddelande är angiven. Lägg till den under Inställningar → Integritet.',
      ),
    ).toBeInTheDocument();
  });

  it('without a linked mailbox points to the settings and keeps the fallbacks', async () => {
    const { drafts } = api({
      context: context({ mailbox: { state: 'none', email_address: null, detects_sent: false } }),
    });
    renderDialog();
    await ready();
    expect(
      screen.getByText(/Anslut Outlook för att skapa utkast direkt i din brevlåda/),
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Öppna e-postinställningar' })).toHaveAttribute(
      'href',
      '/o/exempel/settings/email',
    );
    expect(screen.getByRole('button', { name: 'Skapa utkast i Outlook' })).toBeDisabled();

    await chooseFallback(/Ladda ner som utkast \(\.eml\)/);
    expect(await screen.findByText(/Utkastet har laddats ner/)).toBeInTheDocument();
    expect(drafts[0]).toMatchObject({ open_method: 'eml' });
    expect(downloadFile).toHaveBeenCalledWith(
      `${BASE}/mail/drafts/${String(drafts[0]?.draft_id)}/eml`,
    );
  });

  it('opens the mailto link in the person’s mail program', async () => {
    const { drafts } = api();
    renderDialog();
    await ready();
    await chooseFallback('Öppna i e-postprogram (mailto)');
    expect(await screen.findByText(/Utkastet öppnas i ditt e-postprogram/)).toBeInTheDocument();
    expect(drafts[0]).toMatchObject({ open_method: 'mailto' });
    expect(openMailto).toHaveBeenCalledWith('mailto:asa.oberg@example.com?subject=Hej&body=Hej');
  });

  it('disables mailto for a text that does not fit in a link', async () => {
    api();
    renderDialog();
    await ready();
    fireEvent.change(screen.getByLabelText('Meddelande'), {
      target: { value: 'Hej Åsa! '.repeat(300) },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Andra sätt att öppna' }));
    expect(await screen.findByRole('menuitem', { name: /mailto/ })).toBeDisabled();
    expect(
      screen.getByText('Texten är för lång för mailto. Ladda ner som .eml eller kopiera texten.'),
    ).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: /\.eml/ })).toHaveAttribute(
      'title',
      expect.stringContaining('Nya Outlook kan öppna filen som skrivskyddad'),
    );
  });

  it('shows the too-long message when the server builds no mailto link', async () => {
    api({
      draft: (body) =>
        Response.json(
          {
            draft_id: body.draft_id,
            status: 'created',
            open_method: 'mailto',
            mailto_url: null,
            mailto_reason: 'too_long',
          },
          { status: 201 },
        ),
    });
    renderDialog();
    await ready();
    await chooseFallback('Öppna i e-postprogram (mailto)');
    expect(
      await screen.findByText(
        'Texten är för lång för mailto. Ladda ner som .eml eller kopiera texten.',
      ),
    ).toBeInTheDocument();
    expect(openMailto).not.toHaveBeenCalled();
  });

  it('copies the subject and text, and the recipients', async () => {
    const { drafts } = api();
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
    renderDialog();
    await ready();
    fireEvent.click(screen.getByRole('checkbox', { name: /Bertil Bok/ }));

    await chooseFallback('Kopiera ämne och text');
    expect(await screen.findByText('Kopierat')).toBeInTheDocument();
    expect(writeText).toHaveBeenLastCalledWith(
      'Ämne: Första kontakt Åsa\n\nHej Åsa,\n\nFörsta kontakt',
    );
    await chooseFallback('Kopiera mottagare');
    await waitFor(() =>
      expect(writeText).toHaveBeenLastCalledWith('asa.oberg@example.com, bertil.bok@example.com'),
    );
    expect(drafts.map((d) => d.open_method)).toEqual(['clipboard', 'clipboard']);
    // The same text is the same draft: the second copy does not create another one.
    expect(drafts[1]?.draft_id).toBe(drafts[0]?.draft_id);
    // Copying keeps the dialog open.
    expect(screen.getByLabelText('Meddelande')).toBeInTheDocument();
  });

  it('offers the text to select where the clipboard is unavailable', async () => {
    api();
    vi.stubGlobal('navigator', { ...navigator, clipboard: undefined });
    renderDialog();
    await ready();
    await chooseFallback('Kopiera ämne och text');
    const manual = await screen.findByLabelText('Markera texten och kopiera den:');
    expect(manual).toHaveValue('Ämne: Första kontakt Åsa\n\nHej Åsa,\n\nFörsta kontakt');
  });

  it('an edited text is a new draft', async () => {
    const { drafts } = api();
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText: vi.fn() } });
    renderDialog();
    await ready();
    await chooseFallback('Kopiera ämne och text');
    await waitFor(() => expect(drafts).toHaveLength(1));
    fireEvent.change(screen.getByLabelText('Meddelande'), { target: { value: 'Ny text' } });
    await chooseFallback('Kopiera ämne och text');
    await waitFor(() => expect(drafts).toHaveLength(2));
    expect(drafts[1]?.draft_id).not.toBe(drafts[0]?.draft_id);
  });

  it('the primary button follows the member’s Öppna utkast i choice', async () => {
    const { drafts } = api({ context: context({ default_open_method: 'eml' }) });
    renderDialog();
    await ready();
    expect(screen.queryByRole('button', { name: 'Skapa utkast i Outlook' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Ladda ner som utkast (.eml)' }));
    await waitFor(() => expect(drafts[0]).toMatchObject({ open_method: 'eml' }));
  });

  it('opens Gmail’s compose window in the pre-opened tab and asks whether it was sent (#124)', async () => {
    const gmailUrl =
      'https://mail.google.com/mail/?view=cm&to=asa.oberg%40example.com&su=Hej&body=Hej%20%C3%85sa';
    const { drafts } = api({
      context: context({
        default_open_method: 'gmail',
        mailbox: { state: 'none', email_address: null, detects_sent: false },
      }),
      draft: (body) =>
        Response.json(
          {
            draft_id: body.draft_id,
            status: 'created',
            open_method: 'gmail',
            gmail_url: gmailUrl,
            gmail_body_in_url: true,
            clipboard: { subject_line: 'Ämne: Hej', body: 'Hej Åsa', recipients: '', cc: '' },
          },
          { status: 201 },
        ),
    });
    const tab = fakeTab();
    const open = vi.spyOn(window, 'open').mockReturnValue(tab as unknown as Window);
    renderDialog();
    await ready();

    // No mailbox is needed and no "Anslut Outlook" hint is shown.
    expect(screen.queryByText(/Anslut Outlook/)).toBeNull();
    expect(
      screen.getByText('Utkastet öppnas i Gmail. Du granskar och trycker Skicka själv.'),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Öppna i Gmail' }));

    expect(open).toHaveBeenCalledWith('about:blank', '_blank');
    expect(
      await screen.findByText(
        'Utkastet är öppnat i Gmail i en ny flik. Granska det och tryck Skicka själv.',
      ),
    ).toBeInTheDocument();
    expect(tab.location.href).toBe(gmailUrl);
    expect(tab.opener).toBeNull();
    expect(drafts[0]).toMatchObject({ open_method: 'gmail' });
    // Not counted as sent: the member is asked.
    expect(screen.getByRole('group', { name: 'Har du skickat mejlet?' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Ja, markera som skickat' })).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Inte än' })).toBeEnabled();
  });

  it('copies a text too long for the Gmail link and says to paste it (#124)', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
    api({
      context: context({ default_open_method: 'gmail' }),
      draft: (body) =>
        Response.json(
          {
            draft_id: body.draft_id,
            status: 'created',
            open_method: 'gmail',
            gmail_url: 'https://mail.google.com/mail/?view=cm&to=asa.oberg%40example.com&su=Hej',
            gmail_body_in_url: false,
            clipboard: {
              subject_line: 'Ämne: Hej',
              body: 'En mycket lång text',
              recipients: 'asa.oberg@example.com',
              cc: '',
            },
          },
          { status: 201 },
        ),
    });
    vi.spyOn(window, 'open').mockReturnValue(fakeTab() as unknown as Window);
    renderDialog();
    await ready();
    fireEvent.click(screen.getByRole('button', { name: 'Öppna i Gmail' }));

    expect(
      await screen.findByText('Texten är kopierad – klistra in den i mejlet'),
    ).toBeInTheDocument();
    expect(writeText).toHaveBeenCalledWith('En mycket lång text');
    expect(
      screen.getByText('Texten fick inte plats i länken. Klistra in den i mejlet i Gmail.'),
    ).toBeInTheDocument();
  });

  it('names the Cc recipients that did not fit in the Gmail link (#124)', async () => {
    vi.stubGlobal('navigator', {
      ...navigator,
      clipboard: { writeText: vi.fn().mockResolvedValue(undefined) },
    });
    api({
      context: context({ default_open_method: 'gmail' }),
      draft: (body) =>
        Response.json(
          {
            draft_id: body.draft_id,
            status: 'created',
            open_method: 'gmail',
            gmail_url: 'https://mail.google.com/mail/?view=cm&to=asa.oberg%40example.com&su=Hej',
            gmail_body_in_url: false,
            gmail_subject_in_url: true,
            gmail_missing_recipients: ['bo.ek@example.com'],
            clipboard: {
              subject_line: 'Ämne: Hej',
              body: 'En mycket lång text',
              recipients: 'asa.oberg@example.com',
              cc: 'bo.ek@example.com',
            },
          },
          { status: 201 },
        ),
    });
    vi.spyOn(window, 'open').mockReturnValue(fakeTab() as unknown as Window);
    renderDialog();
    await ready();
    fireEvent.click(screen.getByRole('button', { name: 'Öppna i Gmail' }));

    expect(
      await screen.findByText(
        'Alla mottagare fick inte plats i länken. Lägg till dem själv i Gmail: bo.ek@example.com',
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Ämnet fick inte plats/)).not.toBeInTheDocument();
  });

  it('offers a Gmail link when the browser blocked the new tab (#124)', async () => {
    const gmailUrl = 'https://mail.google.com/mail/?view=cm&to=a%40example.com&su=Hej&body=Hej';
    api({
      context: context({ default_open_method: 'gmail' }),
      draft: (body) =>
        Response.json(
          {
            draft_id: body.draft_id,
            status: 'created',
            open_method: 'gmail',
            gmail_url: gmailUrl,
            gmail_body_in_url: true,
          },
          { status: 201 },
        ),
    });
    vi.spyOn(window, 'open').mockReturnValue(null);
    renderDialog();
    await ready();
    fireEvent.click(screen.getByRole('button', { name: 'Öppna i Gmail' }));

    const link = await screen.findByRole('link', { name: 'Öppna utkastet i Gmail' });
    expect(link).toHaveAttribute('href', gmailUrl);
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  });

  it('explains a mailbox that needs a new sign-in and closes the blank tab', async () => {
    api({
      draft: () => Response.json({ error: { code: 'reauth', request_id: 'r' } }, { status: 409 }),
    });
    const tab = fakeTab();
    vi.spyOn(window, 'open').mockReturnValue(tab as unknown as Window);
    renderDialog();
    await ready();
    fireEvent.click(screen.getByRole('button', { name: 'Skapa utkast i Outlook' }));
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Din Outlook-anslutning behöver förnyas');
    expect(tab.close).toHaveBeenCalledOnce();
    // The fallbacks are still there.
    expect(screen.getByRole('button', { name: 'Andra sätt att öppna' })).toBeEnabled();
  });

  it('says so when Outlook could not create the draft', async () => {
    api({
      draft: () =>
        Response.json(
          { error: { code: 'draft_failed', reason: 'forbidden', request_id: 'r' } },
          { status: 502 },
        ),
    });
    vi.spyOn(window, 'open').mockReturnValue(fakeTab() as unknown as Window);
    renderDialog();
    await ready();
    fireEvent.click(screen.getByRole('button', { name: 'Skapa utkast i Outlook' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Det gick inte att skapa utkastet i Outlook.',
    );
  });

  it('Esc closes; an edited text first asks Stäng utan att spara?', async () => {
    api();
    const onClose = renderDialog();
    const dialog = await ready();
    fireEvent.change(screen.getByLabelText('Meddelande'), { target: { value: 'Min text' } });
    fireEvent.keyDown(dialog, { key: 'Escape' });
    expect(onClose).not.toHaveBeenCalled();
    const question = await screen.findByRole('alertdialog', { name: 'Stäng utan att spara?' });
    fireEvent.click(within(question).getByRole('button', { name: 'Fortsätt skriva' }));
    expect(screen.getByLabelText('Meddelande')).toHaveValue('Min text');

    fireEvent.click(screen.getByRole('button', { name: 'Avbryt' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Stäng' }));
    expect(onClose).toHaveBeenCalledOnce();
  });

  it('Esc closes an untouched dialog at once, and Tab stays inside it', async () => {
    api();
    const onClose = renderDialog();
    const dialog = await ready();
    expect(dialog).toHaveAttribute('aria-modal', 'true');

    const primary = screen.getByRole('button', { name: 'Skapa utkast i Outlook' });
    primary.focus();
    fireEvent.keyDown(dialog, { key: 'Tab' });
    expect(dialog.contains(document.activeElement)).toBe(true);
    expect(document.activeElement).not.toBe(primary);
    const first = document.activeElement as HTMLElement;
    fireEvent.keyDown(dialog, { key: 'Tab', shiftKey: true });
    expect(document.activeElement).toBe(primary);
    expect(first).not.toBe(primary);

    fireEvent.keyDown(dialog, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledOnce();
  });

  it('has no Send button', async () => {
    api();
    renderDialog();
    const dialog = await ready();
    fireEvent.click(screen.getByRole('button', { name: 'Andra sätt att öppna' }));
    const names = [...dialog.querySelectorAll('button, a, [role="menuitem"]')].map(
      (element) => element.textContent?.trim() ?? '',
    );
    expect(names.length).toBeGreaterThan(5);
    expect(names.filter((name) => /^(skicka|send)\b/i.test(name))).toEqual([]);
  });
});

/** What the page behind the dialog reads; each must be refetched once a draft exists. */
const REFRESHED_AFTER_DRAFT = [
  // **Utkast – ej skickat ännu** with **Markera som skickat** on the contact page.
  ['org', 'exempel', 'mail', 'drafts', 'p1'],
  // "Utkast skapat" on the contact's, the company's and the deal's timeline and E-post tab.
  ['org', 'exempel', 'timeline'],
  ['org', 'exempel', 'record-emails'],
  // The record page itself, the lists, Följ upp idag and the sidebar badge.
  ['org', 'exempel', 'record'],
  ['org', 'exempel', 'records'],
  ['org', 'exempel', 'people'],
  ['org', 'exempel', 'follow-ups'],
  ['org', 'exempel', 'notifications', 'summary'],
];

function invalidatedKeys(invalidate: { mock: { calls: unknown[][] } }) {
  return invalidate.mock.calls.map(([filters]) => (filters as { queryKey: unknown }).queryKey);
}

describe('ComposeDialog refreshes the page behind it (#351)', () => {
  it.each([
    {
      method: 'Outlook',
      create: () => {
        vi.spyOn(window, 'open').mockReturnValue(fakeTab() as unknown as Window);
        fireEvent.click(screen.getByRole('button', { name: 'Skapa utkast i Outlook' }));
      },
    },
    { method: '.eml', create: () => chooseFallback(/Ladda ner som utkast \(\.eml\)/) },
    { method: 'mailto', create: () => chooseFallback('Öppna i e-postprogram (mailto)') },
    {
      method: 'copy',
      create: () => {
        vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText: vi.fn() } });
        return chooseFallback('Kopiera ämne och text');
      },
    },
  ])('invalidates the draft chip and the timelines after a $method draft', async ({ create }) => {
    const { drafts } = api();
    const client = createQueryClient();
    const invalidate = vi.spyOn(client, 'invalidateQueries');
    renderDialog({}, client);
    await ready();
    expect(invalidate).not.toHaveBeenCalled();

    await create();
    await waitFor(() => expect(drafts).toHaveLength(1));
    await waitFor(() =>
      expect(invalidatedKeys(invalidate)).toEqual(expect.arrayContaining(REFRESHED_AFTER_DRAFT)),
    );
  });

  it('marks a waiting-drafts query that is already loaded as stale', async () => {
    api();
    const client = createQueryClient();
    client.setQueryData(['org', 'exempel', 'mail', 'drafts', 'p1'], []);
    vi.spyOn(window, 'open').mockReturnValue(fakeTab() as unknown as Window);
    renderDialog({}, client);
    await ready();
    fireEvent.click(screen.getByRole('button', { name: 'Skapa utkast i Outlook' }));
    await screen.findByText('Utkastet har skapats i Outlook');
    expect(client.getQueryState(['org', 'exempel', 'mail', 'drafts', 'p1'])?.isInvalidated).toBe(
      true,
    );
  });

  it('refreshes nothing when no draft was created', async () => {
    api({
      draft: () => Response.json({ error: { code: 'reauth', request_id: 'r' } }, { status: 409 }),
    });
    const client = createQueryClient();
    const invalidate = vi.spyOn(client, 'invalidateQueries');
    vi.spyOn(window, 'open').mockReturnValue(fakeTab() as unknown as Window);
    renderDialog({}, client);
    await ready();
    fireEvent.click(screen.getByRole('button', { name: 'Skapa utkast i Outlook' }));
    await screen.findByRole('alert');
    expect(invalidate).not.toHaveBeenCalled();
  });
});

describe('the mail feature never offers to send (R1)', () => {
  it('has no label in the mail catalog that starts with Skicka or Send', () => {
    const labels: string[] = [];
    const walk = (value: unknown) => {
      if (typeof value === 'string') labels.push(value);
      else if (value && typeof value === 'object') Object.values(value).forEach(walk);
    };
    walk(sv.mail);
    expect(labels.length).toBeGreaterThan(50);
    expect(labels.filter((label) => /^\s*(skicka|send)\b/i.test(label))).toEqual([]);
  });
});

describe('ComposeDialogHost (#75)', () => {
  function renderHost() {
    render(
      <Providers>
        <ComposeDialogHost />
      </Providers>,
    );
  }

  it('opens the dialog for a contact', async () => {
    api();
    renderHost();
    expect(screen.queryByRole('dialog')).toBeNull();
    act(() => openComposeDialog({ contactId: 'p1' }));
    await ready();
    fireEvent.click(screen.getByRole('button', { name: 'Avbryt' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  });

  it('asks which of a company’s contacts to write to', async () => {
    const handlers = api().fetch;
    const fetch = vi.fn(async (url: string, init?: RequestInit) => {
      if (url.startsWith(`${BASE}/records/person`)) {
        return Response.json({
          rows: [
            { id: 'p1', display_name: 'Åsa Öberg' },
            { id: 'p2', display_name: 'Bertil Bok' },
          ],
          next_cursor: null,
          total_count: 2,
        });
      }
      return handlers(url, init);
    });
    vi.stubGlobal('fetch', fetch);
    renderHost();
    act(() => openComposeDialog({ companyId: 'c1', dealId: 'd1' }));

    const picker = await screen.findByRole('dialog', { name: 'Välj kontaktperson' });
    fireEvent.click(await within(picker).findByRole('button', { name: 'Åsa Öberg' }));
    await ready();
    expect(screen.getByLabelText('Koppla till affär')).toHaveValue('d1');
    const listed = fetch.mock.calls
      .map(([url]) => String(url))
      .find((url) => url.startsWith(`${BASE}/records/person`));
    expect(decodeURIComponent(listed ?? '')).toContain('c1');
  });

  it('searches for a contact when none is given', async () => {
    const handlers = api().fetch;
    const fetch = vi.fn(async (url: string, init?: RequestInit) => {
      if (url.startsWith(`${BASE}/search?q=`)) {
        return Response.json({
          groups: {
            company: [],
            deal: [],
            person: [
              {
                entity_type: 'person',
                id: 'p1',
                name: 'Åsa Öberg',
                company: 'Ängsbacka AB',
                job_title: null,
              },
            ],
          },
        });
      }
      return handlers(url, init);
    });
    vi.stubGlobal('fetch', fetch);
    renderHost();
    act(() => openComposeDialog());

    fireEvent.change(await screen.findByLabelText('Sök kontaktperson'), {
      target: { value: 'åsa' },
    });
    fireEvent.click(await screen.findByRole('button', { name: /Åsa Öberg/ }));
    await ready();
    expect(fetch.mock.calls.some(([url]) => String(url).includes('/search?q=%C3%A5sa'))).toBe(true);
  });
});
