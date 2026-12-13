import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback } from 'react';
import { useTranslation } from 'react-i18next';

import type { Stage } from '@/api/deals';
import { api } from '@/lib/api';
import { localizeOption, localizePipeline } from '@/lib/systemValues';
import { orgPath, useOrg } from '@/org/useOrg';

/**
 * Inställningar → Pipelines and Fält och taggar (#46). Reads are open to every member;
 * every write needs `org.settings.update` (the API checks).
 */

export type PipelineTemplate = 'sales_b2b' | 'sponsorship' | 'empty' | 'blank';
export type StageCategory = Stage['category'];

export interface StageSettings extends Stage {
  updated_at: string;
}

export interface PipelineSettings {
  id: string;
  name: string;
  kind: 'sales' | 'sponsorship';
  is_default: boolean;
  currency: string;
  position: number;
  updated_at: string;
  stages: StageSettings[];
  system_key?: string | null;
}

export interface OptionSettings {
  id: string;
  value: string;
  label: string;
  color: string | null;
  position: number;
  is_default: boolean;
  is_system: boolean;
  is_active: boolean;
  usage: number;
  updated_at: string;
  /** Seeded by a template and not renamed (#134); `label` is already in the UI language. */
  system_key?: string | null;
}

export interface OptionField {
  field_key: string;
  label_key: string;
  options: OptionSettings[];
}

export interface TagSettings {
  id: string;
  name: string;
  color: string | null;
  usage: number;
}

export type OptionObject = 'company' | 'person' | 'deal';

/** The same cache entry as `usePipelines()`, with the concurrency tokens. */
export function usePipelineSettings() {
  const { organization } = useOrg();
  const { t } = useTranslation();
  // Seeded names in the UI language (#134). A rename sends only a changed name, and the
  // server then drops the key, so the stage shows exactly as typed from then on.
  const select = useCallback(
    (data: { pipelines: PipelineSettings[] }) => data.pipelines.map((p) => localizePipeline(t, p)),
    [t],
  );
  return useQuery({
    queryKey: ['org', organization.slug, 'pipelines'],
    queryFn: () => api<{ pipelines: PipelineSettings[] }>(orgPath(organization.slug, '/pipelines')),
    select,
  });
}

/** Live deals per stage id. */
export function useDealCounts() {
  const { organization } = useOrg();
  return useQuery({
    queryKey: ['org', organization.slug, 'pipelines', 'deal-counts'],
    queryFn: () =>
      api<{ counts: Record<string, number> }>(orgPath(organization.slug, '/pipelines/deal-counts')),
    select: (data) => data.counts,
  });
}

export function useOptionSettings(objectType: OptionObject) {
  const { organization } = useOrg();
  const { t } = useTranslation();
  const select = useCallback(
    (data: { fields: OptionField[] }) =>
      data.fields.map((field) => ({
        ...field,
        options: field.options.map((o) => localizeOption(t, o)),
      })),
    [t],
  );
  return useQuery({
    queryKey: ['org', organization.slug, 'field-options', 'settings', objectType],
    queryFn: () =>
      api<{ fields: OptionField[] }>(
        orgPath(organization.slug, `/field-options/settings?object_type=${objectType}`),
      ),
    select,
  });
}

export function useTagSettings() {
  const { organization } = useOrg();
  return useQuery({
    queryKey: ['org', organization.slug, 'tags', 'usage'],
    queryFn: () => api<{ tags: TagSettings[] }>(orgPath(organization.slug, '/tags?usage=true')),
    select: (data) => data.tags,
  });
}

/**
 * Refetch everything these settings feed: pipelines, deals, option lists, field metadata
 * (option labels in tables and editors) and tags.
 */
export function useRefreshKunderSettings() {
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  return () =>
    Promise.all(
      ['pipelines', 'deals', 'field-options', 'meta', 'tags', 'companies', 'people'].map((key) =>
        queryClient.invalidateQueries({ queryKey: ['org', organization.slug, key] }),
      ),
    );
}

function path(slug: string, rest: string) {
  return orgPath(slug, rest);
}

export const settingsApi = {
  createPipeline: (
    slug: string,
    body: { name: string; kind: PipelineSettings['kind']; template: PipelineTemplate },
  ) => api(path(slug, '/pipelines'), { method: 'POST', json: body }),

  updatePipeline: (
    slug: string,
    pipeline: PipelineSettings,
    changes: { name?: string; is_default?: boolean },
  ) =>
    api(path(slug, `/pipelines/${pipeline.id}`), {
      method: 'PATCH',
      json: { ...changes, expected_updated_at: pipeline.updated_at },
    }),

  deletePipeline: (slug: string, pipelineId: string, moveTo: string | null) =>
    api(
      path(
        slug,
        `/pipelines/${pipelineId}${moveTo ? `?move_to_stage_id=${encodeURIComponent(moveTo)}` : ''}`,
      ),
      { method: 'DELETE' },
    ),

  createStage: (
    slug: string,
    pipelineId: string,
    body: { name: string; category: StageCategory },
  ) => api(path(slug, `/pipelines/${pipelineId}/stages`), { method: 'POST', json: body }),

  updateStage: (
    slug: string,
    stage: StageSettings,
    pipelineId: string,
    changes: Partial<Pick<Stage, 'name' | 'category' | 'probability' | 'color'>>,
  ) =>
    api(path(slug, `/pipelines/${pipelineId}/stages/${stage.id}`), {
      method: 'PATCH',
      json: { ...changes, expected_updated_at: stage.updated_at },
    }),

  deleteStage: (slug: string, pipelineId: string, stageId: string, moveTo: string | null) =>
    api(
      path(
        slug,
        `/pipelines/${pipelineId}/stages/${stageId}${
          moveTo ? `?move_to_stage_id=${encodeURIComponent(moveTo)}` : ''
        }`,
      ),
      { method: 'DELETE' },
    ),

  reorderStages: (slug: string, pipelineId: string, stageIds: string[]) =>
    api(path(slug, `/pipelines/${pipelineId}/stages/reorder`), {
      method: 'POST',
      json: { stage_ids: stageIds },
    }),

  createOption: (
    slug: string,
    body: { object_type: OptionObject; field_key: string; label: string },
  ) => api(path(slug, '/field-options'), { method: 'POST', json: body }),

  updateOption: (
    slug: string,
    option: OptionSettings,
    changes: Partial<Pick<OptionSettings, 'label' | 'color' | 'is_default' | 'is_active'>>,
  ) =>
    api(path(slug, `/field-options/${option.id}`), {
      method: 'PATCH',
      json: { ...changes, expected_updated_at: option.updated_at },
    }),

  reorderOptions: (slug: string, objectType: OptionObject, fieldKey: string, ids: string[]) =>
    api(path(slug, '/field-options/reorder'), {
      method: 'POST',
      json: { object_type: objectType, field_key: fieldKey, option_ids: ids },
    }),

  createTag: (slug: string, name: string) =>
    api(path(slug, '/tags'), { method: 'POST', json: { name } }),

  updateTag: (slug: string, tagId: string, changes: { name?: string; color?: string | null }) =>
    api(path(slug, `/tags/${tagId}`), { method: 'PATCH', json: changes }),

  deleteTag: (slug: string, tagId: string) =>
    api(path(slug, `/tags/${tagId}`), { method: 'DELETE' }),

  mergeTag: (slug: string, tagId: string, intoTagId: string) =>
    api(path(slug, `/tags/${tagId}/merge`), {
      method: 'POST',
      json: { into_tag_id: intoTagId },
    }),
};
