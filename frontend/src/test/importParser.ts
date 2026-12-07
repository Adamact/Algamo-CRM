import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import { inspectBytes, readSheetBytes } from '@/features/import/parse/parse';
import type { ParseClient } from '@/features/import/parse/parseClient';
import { acceptFile } from '@/features/import/parse/types';

// Vitest runs in frontend/; jsdom's import.meta.url is not a file URL.
const FIXTURES = resolve(process.cwd(), '../tests/fixtures/import') + '/';

const bytesByFile = new WeakMap<File, Uint8Array>();

/** The bytes of a fictional fixture from tests/fixtures/import (#52). */
export function fixtureBytes(name: string): Uint8Array<ArrayBuffer> {
  return new Uint8Array(readFileSync(FIXTURES + name));
}

/** A fictional fixture from tests/fixtures/import (#52) as a `File`. */
export function fixtureFile(name: string, as = name): File {
  const bytes = fixtureBytes(name);
  const file = new File([bytes], as);
  bytesByFile.set(file, bytes);
  return file;
}

/** A small CSV `File` from text (UTF-8). */
export function csvFile(name: string, text: string): File {
  const bytes = new TextEncoder().encode(text);
  const file = new File([bytes], name);
  bytesByFile.set(file, bytes);
  return file;
}

function bytesOf(file: File): Uint8Array {
  const bytes = bytesByFile.get(file);
  if (!bytes) throw new Error(`test file ${file.name} was not made by fixtureFile/csvFile`);
  return bytes;
}

/**
 * The real parser, run in the test's thread: jsdom has no Web Worker. Same checks and
 * results as the worker (parse.worker.ts calls the same functions).
 */
export function inThreadParseClient(): ParseClient & { calls: string[] } {
  const calls: string[] = [];
  return {
    calls,
    async inspectFile(file) {
      calls.push(`inspect ${file.name}`);
      acceptFile(file.name, file.size);
      return inspectBytes(file.name, bytesOf(file));
    },
    async readSheet(file, options) {
      calls.push(`read ${file.name}`);
      acceptFile(file.name, file.size);
      return readSheetBytes(file.name, bytesOf(file), options);
    },
    cancel() {
      calls.push('cancel');
    },
  };
}
