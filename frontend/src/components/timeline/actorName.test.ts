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
    expect(actorName(actor({ type: 'integration', integration: 'api', name: 'Synk' }))).toBe(
      'API: Synk',
    );
  });

  it('names a website form as "Webbformulär: <name>" (#123), with or without the source', () => {
    const form = actor({ type: 'integration', integration: 'inbound_form', name: 'Boka demo' });
    expect(actorName(form)).toBe('Webbformulär: Boka demo');
    expect(actorName(actor({ type: 'integration', name: 'Boka demo' }), 'inbound_form:e1')).toBe(
      'Webbformulär: Boka demo',
    );
    expect(actorName(actor({ type: 'integration', integration: 'inbound_form' }))).toBe('System');
  });

  it('names a member’s change through Claude as "<name> via Claude" (#391)', () => {
    expect(actorName(actor({ user_id: 'u1', name: 'Åsa Öberg' }), 'mcp')).toBe(
      'Åsa Öberg via Claude',
    );
  });

  it('keeps System, Migrering and members as they were', () => {
    expect(actorName(actor({ type: 'system' }))).toBe('System');
    expect(actorName(actor({ type: 'system' }), 'migration')).toBe('Migrering');
    expect(actorName(actor({ user_id: 'u1', name: 'Åsa Öberg' }))).toBe('Åsa Öberg');
  });
});
