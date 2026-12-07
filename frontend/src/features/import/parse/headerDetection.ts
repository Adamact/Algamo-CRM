/** How many rows are searched for the header row. */
const SEARCH_ROWS = 30;

const NUMERIC = /^[-+]?[\d\s.,]+(?:[eE][-+]?\d+)?%?$/;

function isNumeric(text: string): boolean {
  return NUMERIC.test(text.trim());
}

/**
 * The 0-based index of the header row: the first row with at least two non-empty cells,
 * at least half of them non-numeric text and at least half of them distinct. The last
 * condition skips a title or group row whose merged value is repeated across the columns
 * ("Sponsorer 2025" over A2:K2). Falls back to the first row.
 */
export function detectHeaderRow(rows: readonly (readonly string[])[]): number {
  const limit = Math.min(rows.length, SEARCH_ROWS);
  for (let index = 0; index < limit; index += 1) {
    const filled = (rows[index] ?? []).map((value) => value.trim()).filter(Boolean);
    if (filled.length < 2) continue;
    const text = filled.filter((value) => !isNumeric(value)).length;
    const distinct = new Set(filled).size;
    if (text * 2 >= filled.length && distinct * 2 >= filled.length) return index;
  }
  return 0;
}

/**
 * Header names for the columns: empty ones become `Kolumn 3` (its 1-based column) and a
 * repeated name gets its count, `E-post (2)`.
 */
export function uniqueHeaders(values: readonly string[]): string[] {
  const seen = new Map<string, number>();
  const used = new Set<string>();
  return values.map((value, index) => {
    let name = value.trim() || `Kolumn ${index + 1}`;
    const count = (seen.get(name) ?? 0) + 1;
    seen.set(name, count);
    if (count > 1 || used.has(name)) {
      let n = Math.max(count, 2);
      while (used.has(`${name} (${n})`)) n += 1;
      name = `${name} (${n})`;
    }
    used.add(name);
    return name;
  });
}
