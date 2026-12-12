/**
 * The legal documents in docs/legal/ (#113), imported as text at build time (#114): the
 * repository is the only source, and showing them needs no API call. Their front matter
 * carries the version the DPA acceptance sends and the sub-processor list's change date;
 * src/crm/legal/versions.py holds the same values, checked by a backend unit test.
 */
import dpaText from '../../../docs/legal/personuppgiftsbitradesavtal.md?raw';
import subprocessorsText from '../../../docs/legal/underbitraden.md?raw';

export interface LegalDocument {
  version: string;
  /** `changed_at` (YYYY-MM-DD) when the document has one. */
  changedAt: string | null;
  /** The Markdown after the front matter. */
  body: string;
}

/** Split `---\nkey: value\n---\n` front matter from the body. */
export function parseLegalDocument(text: string): LegalDocument {
  const match = /^---\r?\n([\s\S]*?)\r?\n---\r?\n?/.exec(text);
  if (!match) throw new Error('A legal document must start with front matter');
  const meta = new Map<string, string>();
  for (const line of (match[1] ?? '').split(/\r?\n/)) {
    const at = line.indexOf(':');
    if (at > 0) meta.set(line.slice(0, at).trim(), line.slice(at + 1).trim());
  }
  const version = meta.get('version');
  if (!version) throw new Error('A legal document needs a version');
  const body = text.slice(match[0].length).replace(REPO_ONLY, '');
  return { version, changedAt: meta.get('changed_at') ?? null, body };
}

/** A note for readers of the repository (e.g. "Mall, inte juridisk rådgivning"), not the app. */
const REPO_ONLY = /<!-- repo-only[^>]*-->[\s\S]*?<!-- \/repo-only -->\r?\n?/g;

export const DPA = parseLegalDocument(dpaText);
export const SUBPROCESSORS = parseLegalDocument(subprocessorsText);

/** Org admins see the change banner this long after the list changed. */
export const SUBPROCESSOR_BANNER_DAYS = 30;

/** The dismissal key names the change, so the next change shows the banner again. */
export const SUBPROCESSOR_NOTICE_KEY = `subprocessors:${SUBPROCESSORS.changedAt ?? SUBPROCESSORS.version}`;

/** Whether `now` is on the list's change date or in the 30 days after it (local days). */
export function subprocessorChangeIsRecent(now: Date, changedAt = SUBPROCESSORS.changedAt) {
  const [year, month, day] = (changedAt ?? '').split('-').map(Number);
  if (!year || !month || !day) return false;
  const start = new Date(year, month - 1, day);
  const end = new Date(year, month - 1, day + SUBPROCESSOR_BANNER_DAYS);
  return now >= start && now < end;
}
