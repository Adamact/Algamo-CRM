import { describe, expect, it } from 'vitest';

import type { TimelineActor } from '@/api/timeline';
import { actorName } from '@/components/timeline/TimelineItem';
import '@/i18n';

const actor = (extra: Partial<TimelineActor>): TimelineActor => ({
  type: 'user',
  user_id: null,
  name: null,
  inactive: false,
  unknown: false,
  ...extra,
});

describe('actorName', () => {
  it('names a public API key as "API: name" (#136)', () => {
    expect(actorName(actor({ type: 'integration', name: 'Attestro-synk' }), 'api')).toBe(
      'API: Attestro-synk',
    );
    expect(actorName(actor({ type: 'integration' }), 'api')).toBe('API');
  });

  it('keeps System, Migrering and members as they were', () => {
    expect(actorName(actor({ type: 'system' }))).toBe('System');
    expect(actorName(actor({ type: 'system' }), 'migration')).toBe('Migrering');
    expect(actorName(actor({ user_id: 'u1', name: 'Åsa Öberg' }))).toBe('Åsa Öberg');
  });
});
