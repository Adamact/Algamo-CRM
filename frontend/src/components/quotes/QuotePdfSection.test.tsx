import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { Quote, QuoteAttachment } from '@/api/quotes';
import { renderApp, signedInMember } from '@/test/renderApp';
import { emptyTimeline, QUOTE_META, testQuote, testTier } from '@/test/quoteFixtures';

type Handler = (init?: RequestInit) => Response | Promise<Response>;

function pdf(values: Partial<QuoteAttachment> = {}): QuoteAttachment {
  return {
    id: 'a2',
    file_name: 'Offert Åkeri AB.pdf',
    size_bytes: 2 * 1024 * 1024,
    version: 2,
    is_current: true,
    uploaded_by: { id: 'u1', name: 'Åsa Öberg' },
    created_at: '2026-12-02T09:00:00+00:00',
    deleted_at: null,
    download_url: '/api/o/exempel/attachments/a2',
    ...values,
  };
}

function routes(quote: Quote, extra: Record<string, Handler> = {}): Record<string, Handler> {
  return {
    'GET /api/o/exempel/quote-tiers': () => Response.json({ tiers: [testTier()] }),
    'GET /api/o/exempel/settings/sections/quotes': () =>
      Response.json({
        default_validity_days: 14,
        sent_stage_id: null,
        expiry_reminder_working_days: 3,
      }),
    'GET /api/o/exempel/meta/entities': () => Response.json({ entities: [QUOTE_META] }),
    'GET /api/o/exempel/members/assignable': () => Response.json({ members: [] }),
    'GET /api/o/exempel/quotes': () => Response.json({ quotes: [quote], next_cursor: null }),
    [`GET /api/o/exempel/quotes/${quote.id}`]: () => Response.json({ quote }),
    [`GET /api/o/exempel/timeline/quote/${quote.id}`]: emptyTimeline,
    ...extra,
  };
}

async function openPanel() {
  renderApp('/o/exempel/quotes?quote=q1');
  return within(await screen.findByRole('complementary', { name: /OFF-2026/ }));
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('the quote PDF (#122)', () => {
  it('lists the versions with the current one first and names the draft button', async () => {
    const quote = testQuote({ allowed_actions: ['send', 'withdraw'] });
    signedInMember('production', {
      ...routes(quote),
      'GET /api/o/exempel/quotes/q1/attachments': () =>
        Response.json({
          attachments: [
            pdf(),
            pdf({
              id: 'a1',
              version: 1,
              is_current: false,
              download_url: '/api/o/exempel/attachments/a1',
            }),
          ],
        }),
    });
    const panel = await openPanel();
    const section = within(await panel.findByRole('region', { name: 'PDF' }));
    expect(await section.findByText('Version 2 (aktuell)')).toBeInTheDocument();
    expect(section.getByText('Version 1')).toBeInTheDocument();
    const downloads = section.getAllByRole('link', { name: 'Ladda ner' });
    expect(downloads.map((link) => link.getAttribute('href'))).toEqual([
      '/api/o/exempel/attachments/a2',
      '/api/o/exempel/attachments/a1',
    ]);
    expect(
      await panel.findByRole('button', { name: 'Förbered e-post med offert' }),
    ).toBeInTheDocument();
  });

  it('reads Öppna i Gmail for a Gmail user and says the PDF is attached by hand (#124)', async () => {
    const quote = testQuote({
      allowed_actions: ['send', 'withdraw'],
      contact_person_id: 'p1',
      contact_person: { id: 'p1', name: 'Åsa Öberg', deleted: false },
    });
    signedInMember('production', {
      ...routes(quote),
      'GET /api/o/exempel/mail/preferences': () => Response.json({ default_open_method: 'gmail' }),
      'GET /api/o/exempel/quotes/q1/attachments': () => Response.json({ attachments: [pdf()] }),
    });
    const panel = await openPanel();
    const button = await panel.findByRole('button', { name: 'Öppna i Gmail' });
    expect(panel.queryByRole('button', { name: 'Förbered e-post med offert' })).toBeNull();
    await waitFor(() =>
      expect(button).toHaveAccessibleDescription(
        'Gmail kan inte bifoga offertens PDF. Ladda ner den och bifoga den själv.',
      ),
    );
  });

  it('shows the empty state and uploads the file itself', async () => {
    const quote = testQuote({ allowed_actions: ['send', 'withdraw'] });
    let uploaded = false;
    const fetchMock = signedInMember('production', {
      ...routes(quote),
      'GET /api/o/exempel/quotes/q1/attachments': () =>
        Response.json({ attachments: uploaded ? [pdf({ version: 1 })] : [] }),
      'POST /api/o/exempel/quotes/q1/attachments': () => {
        uploaded = true;
        return Response.json(
          { created: true, attachment_id: 'a2', attachments: [pdf({ version: 1 })] },
          { status: 201 },
        );
      },
    });
    const panel = await openPanel();
    const section = within(await panel.findByRole('region', { name: 'PDF' }));
    expect(await section.findByText('Ingen PDF uppladdad')).toBeInTheDocument();
    expect(panel.getByRole('button', { name: 'Förbered e-post' })).toBeInTheDocument();

    const file = new File(['%PDF-1.7 fiktiv'], 'Offert Åkeri AB.pdf', { type: 'application/pdf' });
    const input = section.getByLabelText('Ladda upp PDF', { selector: 'input' });
    fireEvent.change(input, { target: { files: [file] } });

    expect(await section.findByText('Version 1 (aktuell)')).toBeInTheDocument();
    const call = fetchMock.mock.calls.find(
      ([url, init]) => init?.method === 'POST' && String(url).includes('/attachments'),
    );
    expect(String(call?.[0])).toContain('file_name=Offert%20%C3%85keri%20AB.pdf');
    expect(new Headers(call?.[1]?.headers).get('Content-Type')).toBe('application/pdf');
    expect(call?.[1]?.body).toBe(file);
  });

  it('refuses a file that is not a PDF without sending it', async () => {
    const quote = testQuote({ allowed_actions: ['send', 'withdraw'] });
    const fetchMock = signedInMember('production', {
      ...routes(quote),
      'GET /api/o/exempel/quotes/q1/attachments': () => Response.json({ attachments: [] }),
    });
    const panel = await openPanel();
    const section = within(await panel.findByRole('region', { name: 'PDF' }));
    await section.findByText('Ingen PDF uppladdad');
    const file = new File(['PK'], 'kalkyl.xlsx', { type: 'application/vnd.ms-excel' });
    fireEvent.change(section.getByLabelText('Ladda upp PDF', { selector: 'input' }), {
      target: { files: [file] },
    });
    expect(await screen.findByText('Endast PDF-filer upp till 10 MB stöds')).toBeInTheDocument();
    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(false),
    );
  });

  it('takes a .pdf file whose type the system reports as something else', async () => {
    const quote = testQuote({ allowed_actions: ['send', 'withdraw'] });
    const fetchMock = signedInMember('production', {
      ...routes(quote),
      'GET /api/o/exempel/quotes/q1/attachments': () => Response.json({ attachments: [] }),
      'POST /api/o/exempel/quotes/q1/attachments': () =>
        Response.json({ created: true, attachment_id: 'a2', attachments: [] }, { status: 201 }),
    });
    const panel = await openPanel();
    const section = within(await panel.findByRole('region', { name: 'PDF' }));
    await section.findByText('Ingen PDF uppladdad');
    const file = new File(['%PDF-1.7 fiktiv'], 'Skannad offert.PDF', { type: 'application/x-pdf' });
    fireEvent.change(section.getByLabelText('Ladda upp PDF', { selector: 'input' }), {
      target: { files: [file] },
    });
    expect(await screen.findByText('PDF:en är uppladdad')).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(true);
  });

  it('says so when "Visa borttagna" has nothing to show', async () => {
    const quote = testQuote({ allowed_actions: ['send', 'withdraw'] });
    signedInMember('production', {
      ...routes(quote),
      'GET /api/o/exempel/quotes/q1/attachments': () => Response.json({ attachments: [] }),
    });
    const panel = await openPanel();
    const section = within(await panel.findByRole('region', { name: 'PDF' }));
    await section.findByText('Ingen PDF uppladdad');
    fireEvent.click(section.getByRole('button', { name: 'Visa borttagna' }));
    expect(await section.findByText('Inga borttagna versioner')).toBeInTheDocument();
  });
});
