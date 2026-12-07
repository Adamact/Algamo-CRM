/**
 * Header normalization for the auto-mapper (#57), also the fingerprint of saved
 * mappings (#66): case-folded, trimmed, punctuation removed and folded to ASCII with an
 * explicit table, so "Förnamn" and an ASCII-only export's "Fornamn" are the same.
 *
 * Not `Intl.Collator('sv', { sensitivity: 'base' })`: in Swedish collation å, ä and ö
 * are letters of their own, so it does not equate "Förnamn" and "Fornamn".
 */
export const FOLD_TABLE: Readonly<Record<string, string>> = {
  å: 'a',
  ä: 'a',
  à: 'a',
  á: 'a',
  â: 'a',
  æ: 'ae',
  ö: 'o',
  ø: 'o',
  ó: 'o',
  ò: 'o',
  ô: 'o',
  é: 'e',
  è: 'e',
  ê: 'e',
  ë: 'e',
  ü: 'u',
  ú: 'u',
  í: 'i',
  ï: 'i',
  ç: 'c',
  ñ: 'n',
  ß: 'ss',
};

/** Lower case, ASCII-folded, letters and digits only, single spaces. */
export function normalizeHeader(text: string): string {
  const lower = text.normalize('NFC').toLowerCase();
  let folded = '';
  for (const char of lower) folded += FOLD_TABLE[char] ?? char;
  return folded
    .replace(/[^a-z0-9]+/g, ' ')
    .trim()
    .replace(/\s+/g, ' ');
}

/** The header without a parenthesised part: "Telefon (arbete)" -> "telefon". */
export function headerCore(text: string): string {
  return normalizeHeader(text.replace(/\([^)]*\)/g, ' '));
}
