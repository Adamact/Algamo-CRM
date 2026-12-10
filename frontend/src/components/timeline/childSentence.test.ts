import { describe, expect, it } from 'vitest';

import type { TimelineRendererProps } from '@/components/timeline/renderers';
import { childSentence } from '@/components/timeline/ChildItem';
import '@/i18n';

function item(key: string, params: Record<string, string | number>) {
  return {
    kind: 'child',
    id: 'e1',
    occurred_at: '2026-12-08T10:00:00Z',
    actor: { type: 'user', user_id: 'u1', name: 'Anna Berg', inactive: false, unknown: false },
    source: 'ui',
    payload: {
      child_entity_type: 'quote',
      child_id: 'q1',
      action: 'updated',
      message_key: key,
      params,
    },
  } as unknown as TimelineRendererProps['item'];
}

describe('quote edits on the Affär timeline (#120)', () => {
  const base = { number: 'OFF-2026-0001', title: 'Ängsbacka – offert' };

  it('formats money from öre and names the field', () => {
    const sentence = childSentence(
      item('kunder.child.quoteChangedFromTo', {
        ...base,
        field: 'fields.quote.amount',
        old: 199000,
        new: 249000,
        money: 1,
        currency: 'SEK',
      }),
    );
    expect(sentence).toMatch(/^Anna Berg ändrade belopp på offerten OFF-2026-0001 från /);
    expect(sentence).toContain('1 990');
    expect(sentence).toContain('2 490');
  });

  it('shows an empty old value as (tomt)', () => {
    const sentence = childSentence(
      item('kunder.child.quoteChangedFromTo', {
        ...base,
        field: 'fields.quote.valid_until',
        old: '',
        new: '2027-03-31',
      }),
    );
    expect(sentence).toBe(
      'Anna Berg ändrade giltig till på offerten OFF-2026-0001 från (tomt) till 2027-03-31',
    );
  });

  it('names the field only for ids', () => {
    const sentence = childSentence(
      item('kunder.child.quoteChanged', { ...base, field: 'fields.quote.tier' }),
    );
    expect(sentence).toBe('Anna Berg ändrade nivå på offerten OFF-2026-0001');
  });
});
