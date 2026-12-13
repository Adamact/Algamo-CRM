import { api } from '@/lib/api';
import type { AmountInterval } from '@/lib/money';
import { orgPath } from '@/org/useOrg';

/** Global record search for the ⌘K menu (#51). */

export type SearchEntity = 'company' | 'person' | 'deal';

interface Base {
  entity_type: SearchEntity;
  id: string;
  name: string;
}

export type SearchRecord =
  | (Base & {
      entity_type: 'company';
      city: string | null;
      status: string | null;
      /** A system-defined status (#134): named in the reader's language. */
      status_system_key?: string | null;
    })
  | (Base & { entity_type: 'person'; company: string | null; job_title: string | null })
  | (Base & {
      entity_type: 'deal';
      stage: string | null;
      stage_system_key?: string | null;
      amount_minor: number | null;
      currency: string;
      amount_interval: AmountInterval;
    });

export type SearchGroups = Record<SearchEntity, SearchRecord[]>;

export function searchRecords(
  slug: string,
  q: string,
  signal?: AbortSignal,
): Promise<{ groups: SearchGroups }> {
  return api(`${orgPath(slug, '/search')}?q=${encodeURIComponent(q)}`, { signal });
}

export function resolveRecords(
  slug: string,
  ids: string[],
  signal?: AbortSignal,
): Promise<{ records: SearchRecord[] }> {
  return api(`${orgPath(slug, '/search/resolve')}?ids=${ids.map(encodeURIComponent).join(',')}`, {
    signal,
  });
}
