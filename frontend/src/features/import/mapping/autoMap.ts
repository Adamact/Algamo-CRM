import type { ImportEntity, ImportShape, ImportTargets } from '@/api/imports';

import { headerCore, normalizeHeader } from './fold';
import headerSynonyms from './headerSynonyms.json';
import { sniffColumn, type SniffKind } from './sniff';

/** Where a column goes: a field of one of the shape's entities, the import note, or nowhere. */
export type ColumnTarget =
  { kind: 'field'; entity: ImportEntity; field: string } | { kind: 'note' } | { kind: 'ignore' };

export const IGNORE: ColumnTarget = { kind: 'ignore' };
export const NOTE: ColumnTarget = { kind: 'note' };

/** The staged entities of each shape, primary first (crm.imports.staging.SHAPES). */
export const SHAPE_ENTITIES: Record<ImportShape, readonly ImportEntity[]> = {
  companies: ['company'],
  contacts: ['contact'],
  contacts_with_company: ['contact', 'company'],
  deals_with_company_contact: ['deal', 'company', 'contact'],
};

/** Targets a source may map more than one column to. */
export function isMultiUse(target: ColumnTarget): boolean {
  return (
    target.kind === 'note' ||
    (target.kind === 'field' && target.entity === 'contact' && target.field === 'extra_email')
  );
}

export function targetId(target: ColumnTarget): string {
  return target.kind === 'field' ? `${target.entity}.${target.field}` : target.kind;
}

type SynonymKey = keyof typeof headerSynonyms;

interface Synonym {
  key: SynonymKey;
  rank: number;
}

/** Normalized synonym -> the targets it names, in dictionary order. */
const SYNONYMS = new Map<string, Synonym[]>();
for (const [key, words] of Object.entries(headerSynonyms) as [SynonymKey, string[]][]) {
  words.forEach((word, rank) => {
    const normalized = normalizeHeader(word);
    const list = SYNONYMS.get(normalized) ?? [];
    if (!list.some((item) => item.key === key)) list.push({ key, rank });
    SYNONYMS.set(normalized, list);
  });
}

const PRIMARY_NAME: Record<ImportEntity, string> = {
  company: 'name',
  contact: 'full_name',
  deal: 'name',
};

function available(targets: ImportTargets, entity: ImportEntity, field: string): boolean {
  return targets.entities.some(
    (item) => item.entity === entity && item.fields.some((target) => target.field === field),
  );
}

function field(targets: ImportTargets, entity: ImportEntity, name: string): ColumnTarget | null {
  return available(targets, entity, name) ? { kind: 'field', entity, field: name } : null;
}

/** A dictionary key as a target of this shape, or null when the shape has no such field. */
export function resolveKey(
  key: SynonymKey,
  shape: ImportShape,
  targets: ImportTargets,
): ColumnTarget | null {
  const primary = SHAPE_ENTITIES[shape][0] as ImportEntity;
  if (key === 'note') return NOTE;
  if (key === 'primary.name') return field(targets, primary, PRIMARY_NAME[primary]);
  if (key === 'any.owner') return field(targets, primary, 'owner');
  const [entity, name] = key.split('.') as [ImportEntity, string];
  // A contact list's "Företag" is the contact's company, linked at commit (#60).
  if (key === 'company.name' && shape === 'contacts') {
    return field(targets, 'contact', 'company_name');
  }
  return field(targets, entity, name);
}

function sniffTarget(kind: SniffKind, targets: ImportTargets): ColumnTarget | null {
  switch (kind) {
    case 'email':
      return field(targets, 'contact', 'email');
    case 'org_number':
      return field(targets, 'company', 'org_number');
    case 'linkedin':
      return field(targets, 'contact', 'linkedin_url') ?? field(targets, 'company', 'linkedin_url');
    case 'url':
      return field(targets, 'company', 'website_url');
    case 'phone':
      return field(targets, 'contact', 'phone') ?? field(targets, 'company', 'phone');
  }
}

interface Candidate {
  column: number;
  target: ColumnTarget;
  /** 0 exact header, 1 header without "(…)", 2 custom field label, 3 values. */
  stage: number;
  rank: number;
}

function headerCandidates(
  header: string,
  column: number,
  shape: ImportShape,
  targets: ImportTargets,
): Candidate[] {
  const found: Candidate[] = [];
  const forms = [normalizeHeader(header), headerCore(header)];
  forms.forEach((form, stage) => {
    for (const synonym of SYNONYMS.get(form) ?? []) {
      const target = resolveKey(synonym.key, shape, targets);
      if (target) found.push({ column, target, stage, rank: synonym.rank });
    }
  });
  for (const { entity, fields } of targets.entities) {
    for (const target of fields) {
      if (target.custom && target.label && normalizeHeader(target.label) === forms[0]) {
        found.push({
          column,
          target: { kind: 'field', entity, field: target.field },
          stage: 2,
          rank: 0,
        });
      }
    }
  }
  return found;
}

export interface AutoMapInput {
  headers: readonly string[];
  /** Each column's sample values (the parsed rows' `text`). */
  columns: readonly (readonly string[])[];
  shape: ImportShape;
  targets: ImportTargets;
}

/**
 * The first guess of a source's mapping (#57): the header against the synonym dictionary
 * (also without its "(…)" part), then the org's custom field labels, then what the
 * values look like (sniff.ts). A target that takes one column goes to the best guess;
 * everything else, and every empty column, is "Ignorera".
 */
export function autoMap({ headers, columns, shape, targets }: AutoMapInput): ColumnTarget[] {
  const candidates: Candidate[] = [];
  headers.forEach((header, column) => {
    const values = columns[column] ?? [];
    if (!values.some((value) => value.trim())) return;
    const fromHeader = headerCandidates(header, column, shape, targets);
    candidates.push(...fromHeader);
    if (fromHeader.length === 0) {
      const kind = sniffColumn(values);
      const target = kind ? sniffTarget(kind, targets) : null;
      if (target) candidates.push({ column, target, stage: 3, rank: 0 });
    }
  });
  candidates.sort((a, b) => a.stage - b.stage || a.rank - b.rank || a.column - b.column);

  const result: ColumnTarget[] = headers.map(() => IGNORE);
  const assigned = new Set<number>();
  const taken = new Set<string>();
  for (const candidate of candidates) {
    if (assigned.has(candidate.column)) continue;
    const id = targetId(candidate.target);
    if (taken.has(id) && !isMultiUse(candidate.target)) continue;
    result[candidate.column] = candidate.target;
    assigned.add(candidate.column);
    taken.add(id);
  }
  return result;
}

export type MappingProblem =
  | { code: 'required'; shape: ImportShape }
  | { code: 'duplicate'; target: string; columns: number[] };

const CONTACT_REQUIRED = ['first_name', 'last_name', 'full_name', 'email'];

function hasField(mapping: readonly ColumnTarget[], entity: ImportEntity, name: string): boolean {
  return mapping.some(
    (target) => target.kind === 'field' && target.entity === entity && target.field === name,
  );
}

/**
 * What blocks "Nästa: Granska": a missing required field (companies: Namn; contacts: a
 * name or an email; deals: Namn, or Kund and Steg) or a target mapped twice.
 */
export function mappingProblems(
  mapping: readonly ColumnTarget[],
  shape: ImportShape,
): MappingProblem[] {
  const problems: MappingProblem[] = [];
  const required = {
    companies: () => hasField(mapping, 'company', 'name'),
    contacts: () => CONTACT_REQUIRED.some((name) => hasField(mapping, 'contact', name)),
    contacts_with_company: () =>
      CONTACT_REQUIRED.some((name) => hasField(mapping, 'contact', name)),
    deals_with_company_contact: () =>
      hasField(mapping, 'deal', 'name') ||
      (hasField(mapping, 'company', 'name') && hasField(mapping, 'deal', 'stage_id')),
  }[shape];
  if (!required()) problems.push({ code: 'required', shape });

  const byTarget = new Map<string, number[]>();
  mapping.forEach((target, column) => {
    if (target.kind !== 'field' || isMultiUse(target)) return;
    const id = targetId(target);
    byTarget.set(id, [...(byTarget.get(id) ?? []), column]);
  });
  for (const [target, columns] of byTarget) {
    if (columns.length > 1) problems.push({ code: 'duplicate', target, columns });
  }
  return problems;
}
