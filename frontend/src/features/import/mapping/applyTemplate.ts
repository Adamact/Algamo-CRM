import type { TemplateMapping } from '@/api/importMappings';
import type { ImportTargets } from '@/api/imports';
import type { SheetData } from '@/features/import/parse/types';

import { type ColumnTarget, IGNORE } from './autoMap';
import { normalizeHeader } from './fold';
import { type SourceMapping, targetField, withDefaults } from './sourceMapping';

/** What a template refers to that the organization no longer has: "Finns inte längre". */
export type GoneReference =
  | { kind: 'field'; header: string }
  | { kind: 'option'; header: string; value: string }
  | { kind: 'owner'; value: string };

export interface AppliedTemplate {
  mapping: SourceMapping;
  /** The template's headers this file does not have ("3 kolumner i mallen saknas i filen"). */
  missing: string[];
  gone: GoneReference[];
}

/** "Spara mappning…": the source's mapping keyed by header, with its value and owner choices. */
export function templateFromMapping(mapping: SourceMapping): TemplateMapping {
  const values: TemplateMapping['values'] = {};
  mapping.columns.forEach((target, column) => {
    const choices = mapping.values[column];
    const header = mapping.headers[column];
    if (choices && header !== undefined && target.kind === 'field') values[header] = { ...choices };
  });
  return {
    version: 1,
    columns: mapping.headers.map((header, column) => ({
      header,
      target: mapping.columns[column] ?? IGNORE,
    })),
    values,
    owners: { ...mapping.owners },
  };
}

/**
 * Apply a saved mapping to a file (#66). Columns are matched by folded header, in order
 * for repeated headers; new columns stay unmapped ("Ignorera"). A field, option or owner
 * the organization no longer has falls back to "Ignorera", no value or "Ingen ansvarig"
 * and is listed as gone. Values the template does not know get the usual suggestions.
 */
export function applyTemplate(
  template: TemplateMapping,
  data: SheetData,
  shape: SourceMapping['shape'],
  targets: ImportTargets,
): AppliedTemplate {
  const queues = new Map<string, { header: string; target: ColumnTarget }[]>();
  for (const column of template.columns) {
    const key = normalizeHeader(column.header);
    if (!key) continue;
    queues.set(key, [...(queues.get(key) ?? []), column]);
  }
  const gone: GoneReference[] = [];
  const fromTemplate: (string | null)[] = [];
  const columns = data.headers.map((header): ColumnTarget => {
    const match = queues.get(normalizeHeader(header))?.shift();
    fromTemplate.push(match ? match.header : null);
    if (!match) return IGNORE;
    const { target } = match;
    if (target.kind === 'field' && !targetField(targets, target)) {
      gone.push({ kind: 'field', header });
      return IGNORE;
    }
    return target;
  });
  const missing = [...queues.values()].flat().map((column) => column.header);

  // The usual value and owner suggestions first, then the template's choices on top.
  const base = withDefaults(
    {
      shape,
      headers: [...data.headers],
      columns,
      manual: columns.map((_, i) => !!fromTemplate[i]),
    },
    data,
    targets,
  );
  const values = { ...base.values };
  for (const [index, choices] of Object.entries(base.values)) {
    const column = Number(index);
    const header = fromTemplate[column];
    const saved = header !== null && header !== undefined ? template.values[header] : undefined;
    const field = targetField(targets, columns[column] ?? IGNORE);
    if (!saved || !field) continue;
    const options = new Set((field.options ?? []).map((option) => option.value));
    const merged = { ...choices };
    for (const value of Object.keys(choices)) {
      const choice = saved[value];
      if (!choice) continue;
      if (choice.kind === 'option' && !options.has(choice.value)) {
        gone.push({ kind: 'option', header: data.headers[column] ?? '', value });
        merged[value] = { kind: 'empty' };
      } else {
        merged[value] = choice;
      }
    }
    values[column] = merged;
  }
  const members = new Set(targets.members.map((member) => member.user_id));
  const owners = { ...base.owners };
  for (const value of Object.keys(owners)) {
    const choice = template.owners[value];
    if (!choice) continue;
    if (choice.kind === 'member' && !members.has(choice.userId)) {
      gone.push({ kind: 'owner', value });
      owners[value] = { kind: 'none' };
    } else {
      owners[value] = choice;
    }
  }
  return { mapping: { ...base, values, owners }, missing, gone };
}
