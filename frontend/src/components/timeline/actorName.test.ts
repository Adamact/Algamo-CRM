import { describe, expect, it } from 'vitest';

import { actorName } from '@/components/timeline/TimelineItem';

const base = { user_id: null, inactive: false, unknown: false };

describe('actorName', () => {
  it('names a website form as "Webbformulär: <name>" (#123)', () => {
    expect(actorName({ ...base, type: 'integration', name: 'Boka demo' })).toBe(
      'Webbformulär: Boka demo',
    );
  });

  it('calls other non-user actors System', () => {
    expect(actorName({ ...base, type: 'integration', name: null })).toBe('System');
    expect(actorName({ ...base, type: 'system', name: null })).toBe('System');
  });
});
