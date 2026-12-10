import type { EntityMeta } from '@/api/meta';
import type { Quote, QuoteTier } from '@/api/quotes';

/** Fictional quotes and tiers for the Offerter tests (#120). */

export function testQuote(extra: Partial<Quote> = {}): Quote {
  return {
    id: 'q1',
    quote_number: 'OFF-2026-0001',
    title: 'Attestro Kontroll – offert',
    status: 'draft',
    deal_id: 'd1',
    deal: {
      id: 'd1',
      name: 'Attestro Kontroll',
      deleted: false,
      stage: { name: 'Offert skickad', category: 'open' },
    },
    company_id: 'c1',
    company: { id: 'c1', name: 'Ängsbacka AB', deleted: false },
    contact_person_id: null,
    contact_person: null,
    supersedes_quote_id: null,
    tier_id: 't1',
    tier: { id: 't1', name: 'Kontroll 300', is_active: true },
    sponsorship_package_id: null,
    sponsorship_package: null,
    amount_minor: 199_000,
    currency: 'SEK',
    billing_period: 'monthly',
    value_description: null,
    invoice_volume_per_month: 300,
    binding_months: 12,
    valid_until: '2026-12-31',
    sent_at: null,
    decided_at: null,
    decision_reason: null,
    owner_user_id: 'u1',
    owner: { id: 'u1', name: 'Anna Berg', active: true },
    notes: null,
    created_at: '2026-12-01T10:00:00+00:00',
    updated_at: '2026-12-01T10:00:00+00:00',
    deleted_at: null,
    ...extra,
  };
}

export function testTier(extra: Partial<QuoteTier> = {}): QuoteTier {
  return {
    id: 't1',
    name: 'Kontroll 300',
    description: null,
    default_amount_minor: 199_000,
    currency: 'SEK',
    billing_period: 'monthly',
    invoice_quota_per_month: 300,
    binding_months: 12,
    position: 1,
    is_active: true,
    updated_at: '2026-12-01T10:00:00+00:00',
    ...extra,
  };
}

export const QUOTE_META: EntityMeta = {
  entity_type: 'quote',
  singular_key: 'entities.quote.singular',
  definite_key: 'entities.quote.definite',
  href_template: '/o/{org_slug}/quotes?quote={id}',
  ownable: 'owner_user_id',
  fields: {
    title: { type: 'text', label_key: 'fields.quote.title.label', options: null },
    amount_minor: { type: 'money_minor', label_key: 'fields.quote.amount.label', options: null },
  },
};

export const emptyTimeline = () => Response.json({ items: [], next_cursor: null, users: {} });
