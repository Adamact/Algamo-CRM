import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { NewsletterConsent, NewsletterState, PersonNewsletter } from '@/api/newsletter';
import i18n from '@/i18n';
import { isoDate } from '@/lib/format';
import { metaField } from '@/test/metaFields';
import { englishSession, renderApp, signedInMember, TEST_ORG } from '@/test/renderApp';

const PERSON_META = {
  entity_type: 'person',
  singular_key: 'entities.person.singular',
  definite_key: 'entities.person.definite',
  href_template: '/o/{org_slug}/people/{id}',
  ownable: 'owner_user_id',
  fields: [metaField('person', 'first_name', 'text', { editor: 'text' })],
};

const PERSON = {
  id: 'p1',
  display_name: 'Åsa Öberg',
  first_name: 'Åsa',
  last_name: 'Öberg',
  company: null,
  company_id: null,
  owner: null,
  owner_user_id: null,
  emails: [],
  tags: [],
  legal_basis: 'legitimate_interest',
  data_source: 'manual',
  collected_at: '2026-11-01T10:00:00Z',
  do_not_contact: false,
  created_at: '2026-11-01T10:00:00Z',
  updated_at: '2026-11-30T10:00:00Z',
  deleted_at: null,
};

const CONSENT: NewsletterConsent = {
  id: 'c1',
  channel: 'newsletter',
  basis: 'double_opt_in',
  status: 'confirmed',
  source: 'website_form',
  source_detail: 'https://exempel.test/nyhetsbrev',
  email: 'asa.oberg@exempel.test',
  consent_text: 'Ja tack, jag vill få nyhetsbrevet.',
  consent_text_version: '2026-11',
  requested_at: '2026-11-02T08:00:00Z',
  confirmed_at: '2026-11-02T08:05:00Z',
  withdrawn_at: null,
  withdrawal_source: null,
  expired_at: null,
  customer_since: null,
  opt_out_offered_at_collection: null,
  attested_by_user_id: null,
  ip_address: '192.0.2.44',
  user_agent: 'Testläsare/1.0',
};

function newsletter(
  state: NewsletterState,
  since: string | null = null,
  extra: Partial<PersonNewsletter> = {},
): PersonNewsletter {
  const suppressed = ['unsubscribed', 'bounced', 'complaint', 'blocked'].includes(state);
  return {
    status: suppressed ? 'suppressed' : state === 'subscribed' ? 'subscribed' : 'not_subscribed',
    summary: {
      state,
      status: suppressed ? 'suppressed' : (state as 'subscribed'),
      since,
    },
    in_audience: state === 'subscribed',
    suppressed,
    batch_draft_skip_reason: suppressed ? 'suppressed' : null,
    consent: null,
    consents: [],
    suppressions: [],
    ...extra,
  };
}

function page(
  data: PersonNewsletter,
  extra: Record<string, (init?: RequestInit) => Response> = {},
) {
  return signedInMember('production', {
    'GET /api/o/exempel/people/p1': () => Response.json({ person: PERSON }),
    'GET /api/o/exempel/meta/person': () => Response.json(PERSON_META),
    'GET /api/o/exempel/timeline/person/p1': () =>
      Response.json({ items: [], next_cursor: null, users: {} }),
    'GET /api/o/exempel/records/deal': () =>
      Response.json({ rows: [], next_cursor: null, total_count: 0 }),
    'GET /api/o/exempel/people/p1/newsletter': () => Response.json(data),
    ...extra,
  });
}

const MEMBER = () =>
  Response.json({
    ...TEST_ORG,
    membership: { role: 'member', title: null },
    permissions: TEST_ORG.permissions.filter((p) => p !== 'org.settings.update'),
  });

async function section() {
  return screen.findByRole('region', { name: 'Nyhetsbrev' });
}

afterEach(async () => {
  vi.unstubAllGlobals();
  await i18n.changeLanguage('sv');
});

describe('NewsletterSection (#139)', () => {
  it('starts "Customer since" at today in the English UI (#395)', async () => {
    // The date input stayed empty: it was given "14 Dec 2026", which it cannot hold.
    page(newsletter('none'), { 'GET /api/auth/session': englishSession });
    renderApp('/o/exempel/people/p1');

    const region = await screen.findByRole('region', { name: 'Newsletter' });
    fireEvent.click(
      await within(region).findByRole('button', { name: 'Mark as existing customer' }),
    );
    const dialog = await screen.findByRole('dialog', { name: 'Mark as existing customer' });
    expect(within(dialog).getByLabelText('Customer since')).toHaveValue(isoDate());
  });

  it.each([
    ['subscribed', '2026-11-02', 'Prenumererar (bekräftad 2026-11-02)'],
    ['pending', '2026-11-02', 'Väntar på bekräftelse'],
    ['existing_customer', '2024-03-01', 'Befintlig kund'],
    ['none', null, 'Ingen prenumeration'],
    ['unsubscribed', '2026-12-01', 'Avregistrerad 2026-12-01'],
    ['bounced', '2026-12-01', 'Spärrad – studsade'],
    ['complaint', '2026-12-01', 'Spärrad – klagomål'],
    ['blocked', '2026-12-01', 'Spärrad manuellt'],
  ] as const)('shows the chip for %s', async (state, since, text) => {
    page(newsletter(state, since));
    renderApp('/o/exempel/people/p1');
    expect(await within(await section()).findByText(text)).toBeTruthy();
  });

  it('shows the consent proof, with IP address and browser only to admins', async () => {
    const data = newsletter('subscribed', '2026-11-02', { consent: CONSENT, consents: [CONSENT] });
    page(data);
    const { unmount } = renderApp('/o/exempel/people/p1');
    let region = await section();
    fireEvent.click(await within(region).findByRole('button', { name: 'Visa samtyckesbevis' }));
    expect(within(region).getByText('Ja tack, jag vill få nyhetsbrevet.')).toBeTruthy();
    expect(within(region).getByText('Anmälningsformulär på webbplatsen')).toBeTruthy();
    expect(within(region).getByText('2026-11')).toBeTruthy();
    expect(within(region).getByText('192.0.2.44')).toBeTruthy();
    expect(within(region).getByText('Testläsare/1.0')).toBeTruthy();
    unmount();

    // A member never sees them, even from a response that (wrongly) carried them.
    page(data, { 'GET /api/o/exempel/context': MEMBER });
    renderApp('/o/exempel/people/p1');
    region = await section();
    fireEvent.click(await within(region).findByRole('button', { name: 'Visa samtyckesbevis' }));
    expect(within(region).getByText('Ja tack, jag vill få nyhetsbrevet.')).toBeTruthy();
    expect(within(region).queryByText('192.0.2.44')).toBeNull();
    expect(within(region).queryByText('Testläsare/1.0')).toBeNull();
    expect(within(region).queryByText('IP-adress')).toBeNull();
  });

  it('opts a member out and refreshes the chip and the timeline without a reload', async () => {
    let current = newsletter('subscribed', '2026-11-02', { consent: CONSENT });
    const after = newsletter('unsubscribed', '2026-12-11');
    const optOut = vi.fn(() => {
      current = after;
      return Response.json(after);
    });
    const timeline = vi.fn(() => Response.json({ items: [], next_cursor: null, users: {} }));
    page(current, {
      'GET /api/o/exempel/context': MEMBER,
      'GET /api/o/exempel/people/p1/newsletter': () => Response.json(current),
      'POST /api/o/exempel/people/p1/newsletter/opt-out': optOut,
      'GET /api/o/exempel/timeline/person/p1': timeline,
    });
    renderApp('/o/exempel/people/p1');

    const region = await section();
    fireEvent.click(
      await within(region).findByRole('button', {
        name: 'Avregistrera från nyhetsbrev och utskick',
      }),
    );
    const dialog = await screen.findByRole('alertdialog', {
      name: 'Avregistrera från nyhetsbrev och utskick?',
    });
    expect(within(dialog).getByText(/Detta kan inte ångras här/)).toBeTruthy();
    fireEvent.change(within(dialog).getByLabelText('Anteckning (valfri)'), {
      target: { value: 'Bad i telefon om att slippa nyhetsbrevet.' },
    });
    const callsBefore = timeline.mock.calls.length;
    fireEvent.click(within(dialog).getByRole('button', { name: 'Avregistrera' }));

    await waitFor(() => expect(optOut).toHaveBeenCalledTimes(1));
    expect(JSON.parse(String((optOut.mock.calls[0] as unknown as [RequestInit])[0].body))).toEqual({
      note: 'Bad i telefon om att slippa nyhetsbrevet.',
    });
    expect(await within(region).findByText('Avregistrerad 2026-12-11')).toBeTruthy();
    await waitFor(() => expect(timeline.mock.calls.length).toBeGreaterThan(callsBefore));
    expect(screen.queryByRole('alertdialog')).toBeNull();
    // Opted out: nothing more to opt out of.
    expect(
      within(region).queryByRole('button', { name: 'Avregistrera från nyhetsbrev och utskick' }),
    ).toBeNull();
  });

  it('needs the opt-out checkbox and shows the server error inline', async () => {
    const save = vi.fn(() =>
      Response.json({ error: { code: 'company_not_customer', request_id: 'r' } }, { status: 422 }),
    );
    page(newsletter('none'), {
      'POST /api/o/exempel/people/p1/newsletter/existing-customer': save,
    });
    renderApp('/o/exempel/people/p1');

    const region = await section();
    fireEvent.click(
      await within(region).findByRole('button', { name: 'Markera som befintlig kund' }),
    );
    const dialog = await screen.findByRole('dialog', { name: 'Markera som befintlig kund' });
    expect(within(dialog).getByText(/Gäller bara egna, liknande produkter/)).toBeTruthy();
    const submit = within(dialog).getByRole('button', { name: 'Markera som befintlig kund' });
    expect(submit).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText('Kund sedan'), {
      target: { value: '2024-03-01' },
    });
    fireEvent.click(
      within(dialog).getByRole('checkbox', {
        name: 'Kunden fick vid insamlingen tydlig information om att utskick kan avböjas kostnadsfritt',
      }),
    );
    expect(submit).not.toBeDisabled();
    fireEvent.click(submit);

    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'Företaget är inte markerat som kund.',
    );
    expect(JSON.parse(String((save.mock.calls[0] as unknown as [RequestInit])[0].body))).toEqual({
      customer_since: '2024-03-01',
      opt_out_offered_at_collection: true,
    });
  });

  it('withdraws the existing-customer basis', async () => {
    const consent: NewsletterConsent = {
      ...CONSENT,
      basis: 'existing_customer',
      source: 'crm_manual',
      consent_text: null,
      customer_since: '2024-03-01',
    };
    const end = vi.fn(() => Response.json(newsletter('none')));
    page(newsletter('existing_customer', '2024-03-01', { consent }), {
      'DELETE /api/o/exempel/people/p1/newsletter/existing-customer': end,
    });
    renderApp('/o/exempel/people/p1');

    const region = await section();
    fireEvent.click(
      await within(region).findByRole('button', { name: 'Ta bort grund befintlig kund' }),
    );
    await waitFor(() => expect(end).toHaveBeenCalledTimes(1));
    expect(await within(region).findByText('Ingen prenumeration')).toBeTruthy();
  });
});
