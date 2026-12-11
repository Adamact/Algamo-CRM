import type { ImportShape } from '@/api/imports';
import type { ColumnTarget } from '@/features/import/mapping/autoMap';
import type { OwnerChoice, ValueChoice } from '@/features/import/mapping/sourceMapping';
import { api } from '@/lib/api';
import { orgPath } from '@/org/useOrg';

/**
 * A saved column mapping (#66), keyed by header so it applies to a file whose columns
 * moved. Custom fields are `cf_<key>` and options their `value`: never labels.
 */
export interface TemplateMapping {
  version: 1;
  columns: { header: string; target: ColumnTarget }[];
  /** Per header of a select column: each value's choice. */
  values: Record<string, Record<string, ValueChoice>>;
  /** Per "Ansvarig" value. */
  owners: Record<string, OwnerChoice>;
}

export interface MappingTemplate {
  id: string;
  name: string;
  shape: ImportShape;
  headers: string[];
  created_at: string;
  updated_at: string;
  deleted_at: string | null;
  created_by_name: string | null;
  /** On create, get and suggest. */
  mapping?: TemplateMapping;
}

export interface SuggestedTemplate extends MappingTemplate {
  mapping: TemplateMapping;
  /** The same headers (fingerprint) rather than most of them. */
  exact: boolean;
  /** The share of the template's headers in the file, 0.8 to 1. */
  coverage: number;
}

function path(slug: string, rest = ''): string {
  return orgPath(slug, `/import-mappings${rest}`);
}

export function importMappingsKey(slug: string) {
  return ['org', slug, 'import-mappings'] as const;
}

export async function fetchMappingTemplates(
  slug: string,
  includeDeleted: boolean,
): Promise<MappingTemplate[]> {
  const { templates } = await api<{ templates: MappingTemplate[] }>(
    path(slug, includeDeleted ? '?include_deleted=true' : ''),
  );
  return templates;
}

/** "Den här filen liknar ”Mässlista”": the best template for these headers, or null. */
export async function suggestMappingTemplate(
  slug: string,
  shape: ImportShape,
  headers: readonly string[],
): Promise<SuggestedTemplate | null> {
  const query = new URLSearchParams({ shape });
  for (const header of headers) query.append('headers', header);
  const { template } = await api<{ template: SuggestedTemplate | null }>(
    path(slug, `/suggest?${query.toString()}`),
  );
  return template;
}

export async function saveMappingTemplate(
  slug: string,
  body: { name: string; shape: ImportShape; headers: string[]; mapping: TemplateMapping },
): Promise<MappingTemplate> {
  const { template } = await api<{ template: MappingTemplate }>(path(slug), {
    method: 'POST',
    json: body,
  });
  return template;
}

export async function renameMappingTemplate(
  slug: string,
  id: string,
  name: string,
): Promise<MappingTemplate> {
  const { template } = await api<{ template: MappingTemplate }>(
    path(slug, `/${encodeURIComponent(id)}`),
    { method: 'PATCH', json: { name } },
  );
  return template;
}

export function deleteMappingTemplate(slug: string, id: string): Promise<unknown> {
  return api(path(slug, `/${encodeURIComponent(id)}`), { method: 'DELETE' });
}

export function restoreMappingTemplate(slug: string, id: string): Promise<unknown> {
  return api(path(slug, `/${encodeURIComponent(id)}/restore`), { method: 'POST' });
}
