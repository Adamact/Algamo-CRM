import { describe, expect, it } from 'vitest';

import type { ImportSource } from '@/api/imports';
import { KUNDER_COMMANDS } from '@/features/command-menu/kunderCommands';

import {
  draftFromSaved,
  fileCount,
  isDuplicate,
  isReady,
  planSourceChanges,
  type SourceDraft,
} from './sources';

const SAVED: ImportSource = {
  id: 's1',
  batch_id: 'b1',
  position: 0,
  file_name: 'kunder.csv',
  sheet_name: null,
  file_size_bytes: 120,
  file_sha256: 'a'.repeat(64),
  row_count: 2,
  header_row_index: 0,
  encoding: 'windows-1252',
  delimiter: ';',
  shape: 'companies',
};

function loaded(draft: SourceDraft, rows: number, headerRowIndex = 0): SourceDraft {
  return {
    ...draft,
    file: new File(['x'], draft.fileName),
    detectedEncoding: 'windows-1252',
    detectedDelimiter: ';',
    reading: false,
    data: {
      headers: ['Företag'],
      rows: Array.from({ length: rows }, () => [{ text: 'x', type: 's' as const }]),
      warnings: [],
      headerRowIndex,
      rowNumbers: Array.from({ length: rows }, (_, index) => headerRowIndex + index + 2),
    },
  };
}

describe('planSourceChanges', () => {
  it('changes nothing for a source read as it was saved', () => {
    expect(planSourceChanges([loaded(draftFromSaved(SAVED), 2)], [])).toEqual([]);
  });

  it('patches the header row, shape and row count', () => {
    const draft = { ...loaded(draftFromSaved(SAVED), 1, 1), shape: 'contacts' as const };
    expect(planSourceChanges([draft], [])).toMatchObject([
      {
        kind: 'update',
        sourceId: 's1',
        patch: { header_row_index: 1, shape: 'contacts', row_count: 1 },
      },
    ]);
  });

  it('replaces a source read with another encoding, deletes first', () => {
    const changed = { ...loaded(draftFromSaved(SAVED), 2), encoding: 'utf-8' as const };
    const added = {
      ...loaded(draftFromSaved({ ...SAVED, id: 's2', file_sha256: 'b'.repeat(64) }), 2),
      saved: null,
    };
    const plan = planSourceChanges([changed, added], ['s9']);
    expect(plan.map((change) => change.kind)).toEqual(['delete', 'delete', 'replace', 'add']);
    expect(plan[2]).toMatchObject({ metadata: { encoding: 'utf-8', delimiter: ';' } });
  });

  it('knows a file and sheet once, and counts files', () => {
    const one = loaded(draftFromSaved(SAVED), 2);
    const sheet = { ...one, key: 'other', sheetName: 'Blad 2' };
    expect(isDuplicate([one], { sha256: one.sha256, sheetName: null })).toBe(true);
    expect(isDuplicate([one], sheet)).toBe(false);
    expect(fileCount([one, sheet])).toBe(1);
  });
});

describe('isReady', () => {
  it('holds back a CSV with a broken quote until the file is fixed (#288)', () => {
    const draft = loaded(draftFromSaved(SAVED), 2);
    expect(isReady(draft)).toBe(true);
    const broken = {
      ...draft,
      data: { ...draft.data!, warnings: [{ code: 'unclosed_quote' as const, row: 2 }] },
    };
    expect(isReady(broken)).toBe(false);
  });
});

describe('⌘K "Importera poster"', () => {
  const command = KUNDER_COMMANDS.find((item) => item.id === 'create.import');

  it('opens the wizard for members who may import, and is hidden otherwise', () => {
    const navigated: string[] = [];
    const ctx = {
      navigate: (to: string) => navigated.push(to),
      orgPath: (path: string) => `/o/exempel${path}`,
      logout: async () => undefined,
      userId: 'u1',
      record: null,
    };
    expect(command?.isVisible?.({ ...ctx, can: () => false })).toBe(false);
    expect(command?.isVisible?.({ ...ctx, can: (p) => p === 'import' })).toBe(true);
    void command?.run({ ...ctx, can: () => true });
    expect(navigated).toEqual(['/o/exempel/importera']);
  });
});
