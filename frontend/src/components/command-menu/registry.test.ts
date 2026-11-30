import { describe, expect, it } from 'vitest';

import { matchesQuery, normalize } from '@/components/command-menu/normalize';
import { type Command, getCommands, registerCommands } from '@/components/command-menu/registry';

function fake(id: string, overrides: Partial<Command> = {}): Command {
  return {
    id,
    labelKey: 'commandMenu.commands.goCompanies',
    group: 'other',
    availability: 'global',
    run: () => undefined,
    ...overrides,
  };
}

describe('normalize', () => {
  it('ignores case and diacritics', () => {
    expect(normalize('  Affärer ')).toBe('affarer');
    expect(normalize('FÖRETAG')).toBe('foretag');
    expect(normalize('Åsa Öhman')).toBe('asa ohman');
  });

  it('matches every query word against the label and keywords', () => {
    expect(matchesQuery('affar', 'Gå till Affärer')).toBe(true);
    expect(matchesQuery('foretag', 'Gå till Företag')).toBe(true);
    expect(matchesQuery('sponsor', 'Gå till Företag', ['kund', 'sponsor'])).toBe(true);
    expect(matchesQuery('gå sponsor', 'Gå till Företag', ['sponsor'])).toBe(true);
    expect(matchesQuery('faktura', 'Gå till Företag', ['kund'])).toBe(false);
    expect(matchesQuery('   ', 'anything')).toBe(true);
  });
});

describe('registry', () => {
  it('registers commands and the returned function removes exactly them', () => {
    const before = getCommands().length;
    const unregister = registerCommands([fake('test.a'), fake('test.b')]);
    expect(getCommands().map((c) => c.id)).toEqual(expect.arrayContaining(['test.a', 'test.b']));

    unregister();

    expect(getCommands()).toHaveLength(before);
    expect(getCommands().some((c) => c.id.startsWith('test.'))).toBe(false);
  });

  it('replaces a command registered again under the same id', () => {
    const first = registerCommands([fake('test.same', { group: 'other' })]);
    const second = registerCommands([fake('test.same', { group: 'navigate' })]);

    expect(getCommands().filter((c) => c.id === 'test.same')).toEqual([
      expect.objectContaining({ group: 'navigate' }),
    ]);

    first(); // the replaced registration no longer removes the new one
    expect(getCommands().some((c) => c.id === 'test.same')).toBe(true);
    second();
    expect(getCommands().some((c) => c.id === 'test.same')).toBe(false);
  });
});
