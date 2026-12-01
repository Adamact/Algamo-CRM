/**
 * LinkedIn links for "Snabbregistrera kontakt" (#65). The URL is only normalized and its
 * slug turned into a name suggestion: nothing ever requests linkedin.com (no fetch, no
 * unfurl, no preview image).
 */

export interface LinkedInLink {
  /** `https://www.linkedin.com/in/<slug>` or `.../company/<slug>`. */
  url: string;
  kind: 'person' | 'company';
  slug: string;
}

const HOST = /^(?:[a-z]{1,3}\.)?linkedin\.com$/i;

/** A profile or company URL in its canonical form, or null when it is not one. */
export function normalizeLinkedIn(input: string): LinkedInLink | null {
  const text = input.trim();
  if (!text) return null;
  let url: URL;
  try {
    url = new URL(/^https?:\/\//i.test(text) ? text : `https://${text}`);
  } catch {
    return null;
  }
  const host = url.hostname.replace(/^www\./i, '');
  if (!HOST.test(host)) return null;
  const [kind, slug] = url.pathname.split('/').filter(Boolean);
  if (!slug || (kind !== 'in' && kind !== 'company')) return null;
  const clean = slug.replace(/\/+$/, '');
  return {
    url: `https://www.linkedin.com/${kind}/${clean}`,
    kind: kind === 'in' ? 'person' : 'company',
    slug: clean,
  };
}

function capitalize(word: string): string {
  return word ? word[0]!.toLocaleUpperCase('sv-SE') + word.slice(1) : word;
}

/**
 * "anna-%C3%B6berg-1a2b3c" -> "Anna Öberg": percent-decoded (å/ä/ö survive), a trailing
 * id segment dropped, split on "-", capitalised. Only a suggestion; always editable.
 */
export function nameFromSlug(slug: string): string {
  let text = slug;
  try {
    text = decodeURIComponent(slug);
  } catch {
    // Keep the slug as it is.
  }
  const words = text.split('-').filter(Boolean);
  // LinkedIn appends an id like "1a2b3c" or "12345678": letters and digits mixed, or digits.
  while (words.length > 1 && /\d/.test(words[words.length - 1] ?? '')) words.pop();
  return words.map((word) => capitalize(word.toLocaleLowerCase('sv-SE'))).join(' ');
}

/** "Anna Öberg" -> first and last name (the last word is the last name). */
export function splitName(name: string): { first: string; last: string } {
  const words = name.trim().split(/\s+/);
  if (words.length < 2) return { first: words[0] ?? '', last: '' };
  return { first: words.slice(0, -1).join(' '), last: words[words.length - 1] ?? '' };
}
