import type { ImportTargetMember, ImportTargetOption } from '@/api/imports';

import { normalizeHeader } from './fold';
import valueSynonyms from './valueSynonyms.json';

/** Option label -> the cell values that mean it, per target (`entity.field`). */
const SYNONYMS: Readonly<Record<string, Readonly<Record<string, readonly string[]>>>> =
  valueSynonyms;

/** The option "Annat" gets every value nothing else matched, where a field has it. */
const FALLBACK_LABEL = 'Annat';

/**
 * The option a cell value means (#57): the option's label or value, ignoring case and
 * å/ä/ö, then the value synonyms of the target (`valueSynonyms.json`, keyed by option
 * label so organizations can add their own). Null when nothing matches.
 */
export function matchOption(
  value: string,
  options: readonly ImportTargetOption[],
  targetId: string,
): string | null {
  const wanted = normalizeHeader(value);
  if (!wanted) return null;
  const direct = options.find(
    (option) =>
      normalizeHeader(option.label) === wanted || normalizeHeader(option.value) === wanted,
  );
  if (direct) return direct.value;
  const synonyms = SYNONYMS[targetId] ?? {};
  for (const option of options) {
    const words = synonyms[option.label] ?? [];
    if (words.some((word) => normalizeHeader(word) === wanted)) return option.value;
  }
  return null;
}

/** Like `matchOption`, but suggests "Annat" for a field that has it (lead sources). */
export function suggestOption(
  value: string,
  options: readonly ImportTargetOption[],
  targetId: string,
): string | null {
  const matched = matchOption(value, options, targetId);
  if (matched) return matched;
  if (!SYNONYMS[targetId]?.[FALLBACK_LABEL]) return null;
  return options.find((option) => option.label === FALLBACK_LABEL)?.value ?? null;
}

/**
 * The active member an "Ansvarig" value names: by email, then full name, then a first
 * name only one member has. Null otherwise (a former member, a nickname, …).
 */
export function matchOwner(value: string, members: readonly ImportTargetMember[]): string | null {
  const raw = value.trim();
  if (!raw) return null;
  const email = raw.toLowerCase();
  const byEmail = members.find((member) => member.email.toLowerCase() === email);
  if (byEmail) return byEmail.user_id;
  const wanted = normalizeHeader(raw);
  const byName = members.filter((member) => normalizeHeader(member.name) === wanted);
  if (byName.length === 1) return byName[0]?.user_id ?? null;
  if (wanted.includes(' ')) return null;
  const byFirst = members.filter((member) => normalizeHeader(member.name).split(' ')[0] === wanted);
  return byFirst.length === 1 ? (byFirst[0]?.user_id ?? null) : null;
}
