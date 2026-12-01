/**
 * Does a value look like a Swedish personnummer (or samordningsnummer)? Used before
 * staging an import (#57), so personnummer never leave the browser unless an admin says
 * so. The twin of `looks_like_personal_id` in src/crm/normalize/personal_id.py (#53);
 * tests/fixtures/normalize/vectors.json keeps the two identical.
 */
const SHAPE = /^(?:(19|20))?(\d{2})(\d{2})(\d{2})[-+]?(\d{4})$/;

function luhnValid(digits: string): boolean {
  let total = 0;
  for (let index = 0; index < digits.length; index += 1) {
    const product = Number(digits[index]) * (index % 2 === 0 ? 2 : 1);
    total += product > 9 ? product - 9 : product;
  }
  return total % 10 === 0;
}

function realDate(year: number, month: number, day: number): boolean {
  if (month < 1 || month > 12 || day < 1) return false;
  const date = new Date(Date.UTC(year, month - 1, day));
  return (
    date.getUTCFullYear() === year && date.getUTCMonth() === month - 1 && date.getUTCDate() === day
  );
}

export function looksLikePersonalId(value: unknown): boolean {
  const text = value === null || value === undefined ? '' : String(value).trim().replace(/ /g, '');
  const match = SHAPE.exec(text);
  if (!match) return false;
  const [, century, yy = '', mm = '', dd = '', tail = ''] = match;
  const month = Number(mm);
  let day = Number(dd);
  if (day > 60) day -= 60; // samordningsnummer
  const years = century ? [Number(century + yy)] : [1900 + Number(yy), 2000 + Number(yy)];
  if (!years.some((year) => realDate(year, month, day))) return false;
  return luhnValid(yy + mm + dd + tail);
}
