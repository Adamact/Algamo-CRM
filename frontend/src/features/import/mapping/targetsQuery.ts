import { fetchImportTargets, type ImportShape, type ImportTargets } from '@/api/imports';

export type TargetsByShape = Partial<Record<ImportShape, ImportTargets>>;

export function importTargetsKey(slug: string, shapes: readonly ImportShape[]) {
  return ['imports', slug, 'targets', ...shapes] as const;
}

/** The targets of every shape in the batch, in one query (usually just one shape). */
export async function fetchTargets(
  slug: string,
  shapes: readonly ImportShape[],
): Promise<TargetsByShape> {
  const found: TargetsByShape = {};
  for (const targets of await Promise.all(shapes.map((shape) => fetchImportTargets(slug, shape)))) {
    found[targets.shape] = targets;
  }
  return found;
}
