/**
 * Checks the i18n catalog (run with `npm run check-i18n`, part of `npm run ci`):
 * - the catalog is valid UTF-8 without a BOM and valid JSON;
 * - every value is a non-empty string;
 * - every key is used in the source (plural keys `x_one`/`x_other` count as `x`).
 *   Keys reserved for upcoming work go in `i18n-unused-ignore.txt`; they are
 *   reported as warnings instead of errors.
 */
import { readdirSync, readFileSync } from 'node:fs';
import { dirname, join, relative, resolve, sep } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const PLURAL_SUFFIX = /_(zero|one|two|few|many|other)$/;
const SOURCE_FILE = /\.(ts|tsx)$/;
const TEST_FILE = /\.test\.(ts|tsx)$/;

export interface CheckResult {
  errors: string[];
  warnings: string[];
}

export interface CheckInput {
  catalog: Uint8Array;
  sources: string[];
  ignored: Set<string>;
}

function flatten(value: unknown, prefix: string, out: Map<string, unknown>): Map<string, unknown> {
  if (value !== null && typeof value === 'object' && !Array.isArray(value)) {
    for (const [key, child] of Object.entries(value)) {
      flatten(child, prefix ? `${prefix}.${key}` : key, out);
    }
  } else {
    out.set(prefix, value);
  }
  return out;
}

function isUsed(key: string, sources: string[]): boolean {
  return sources.some(
    (source) =>
      source.includes(`'${key}'`) || source.includes(`"${key}"`) || source.includes(`\`${key}\``),
  );
}

export function checkCatalog({ catalog, sources, ignored }: CheckInput): CheckResult {
  const errors: string[] = [];
  const warnings: string[] = [];

  if (catalog[0] === 0xef && catalog[1] === 0xbb && catalog[2] === 0xbf) {
    errors.push('catalog starts with a UTF-8 BOM');
  }

  let text: string;
  try {
    text = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(catalog);
  } catch {
    errors.push('catalog is not valid UTF-8');
    return { errors, warnings };
  }

  let parsed: unknown;
  try {
    parsed = JSON.parse(text.charCodeAt(0) === 0xfeff ? text.slice(1) : text);
  } catch (error) {
    errors.push(`catalog is not valid JSON: ${(error as Error).message}`);
    return { errors, warnings };
  }

  const entries = flatten(parsed, '', new Map());
  const usedBaseKeys = new Set<string>();

  for (const [key, value] of entries) {
    if (typeof value !== 'string') {
      errors.push(`${key}: value must be a string`);
      continue;
    }
    if (value.trim() === '') {
      errors.push(`${key}: empty value`);
    }

    const baseKey = key.replace(PLURAL_SUFFIX, '');
    if (usedBaseKeys.has(baseKey)) continue;
    if (isUsed(baseKey, sources)) {
      usedBaseKeys.add(baseKey);
      if (ignored.has(baseKey)) {
        warnings.push(`${baseKey}: used in the source, remove it from the ignore file`);
      }
    } else if (ignored.has(baseKey)) {
      warnings.push(`${baseKey}: unused (ignored)`);
    } else {
      errors.push(`${baseKey}: unused in the source`);
    }
  }

  const baseKeys = new Set([...entries.keys()].map((key) => key.replace(PLURAL_SUFFIX, '')));
  for (const key of ignored) {
    if (!baseKeys.has(key)) {
      warnings.push(`${key}: in the ignore file but not in the catalog`);
    }
  }

  return { errors, warnings: [...new Set(warnings)] };
}

export function parseIgnoreFile(text: string): Set<string> {
  return new Set(
    text
      .split(/\r?\n/)
      .map((line) => line.replace(/#.*$/, '').trim())
      .filter(Boolean),
  );
}

function listSourceFiles(dir: string, skipDir: string): string[] {
  const files: string[] = [];
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) {
      if (path !== skipDir && entry.name !== 'test') files.push(...listSourceFiles(path, skipDir));
    } else if (SOURCE_FILE.test(entry.name) && !TEST_FILE.test(entry.name)) {
      files.push(path);
    }
  }
  return files;
}

function main(argv: string[]): number {
  const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
  const catalogPath = resolve(argv[0] ?? join(root, 'src', 'i18n', 'locales', 'sv.json'));
  const srcDir = join(root, 'src');
  const sources = listSourceFiles(srcDir, join(srcDir, 'i18n', 'locales')).map((file) =>
    readFileSync(file, 'utf-8'),
  );
  const ignored = parseIgnoreFile(
    readFileSync(join(root, 'scripts', 'i18n-unused-ignore.txt'), 'utf-8'),
  );

  const { errors, warnings } = checkCatalog({
    catalog: readFileSync(catalogPath),
    sources,
    ignored,
  });

  const name = relative(root, catalogPath).split(sep).join('/');
  for (const warning of warnings) console.warn(`warning ${name}: ${warning}`);
  for (const error of errors) console.error(`error   ${name}: ${error}`);
  if (errors.length > 0) {
    console.error(`check-i18n: ${errors.length} error(s)`);
    return 1;
  }
  console.log(`check-i18n: ok (${warnings.length} warning(s))`);
  return 0;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  process.exitCode = main(process.argv.slice(2));
}
