/** "Anna Berg" -> "AB", "Älgamo" -> "ÄL", "" -> "?". */
export function initials(name: string): string {
  const words = name.trim().split(/\s+/).filter(Boolean);
  if (words.length === 0) return '?';
  const [first = '', second] = words;
  const letters = second ? [...first][0]! + [...second][0]! : [...first].slice(0, 2).join('');
  return letters.toLocaleUpperCase('sv-SE');
}

/** Initials in a circle. Decorative: the name is always shown or labelled next to it. */
export function Avatar({ name, variant = 'user' }: { name: string; variant?: 'user' | 'org' }) {
  return (
    <span className={`avatar avatar--${variant}`} aria-hidden="true">
      {initials(name)}
    </span>
  );
}
