/**
 * Search text for the command menu: case- and diacritics-insensitive, so "affar" finds
 * "Affärer" and "FORETAG" finds "Företag".
 */
export function normalize(text: string): string {
  return text.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase().trim();
}

/** Every word of the query occurs in the label or one of the keywords. */
export function matchesQuery(query: string, label: string, keywords: readonly string[] = []) {
  const words = normalize(query).split(/\s+/).filter(Boolean);
  if (words.length === 0) return true;
  const haystack = normalize([label, ...keywords].join(' '));
  return words.every((word) => haystack.includes(word));
}
