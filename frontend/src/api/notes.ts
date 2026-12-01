import { useQuery, useQueryClient } from '@tanstack/react-query';

import type { RecordEntity } from '@/api/patchRecord';
import { api } from '@/lib/api';
import { orgPath, useOrg } from '@/org/useOrg';

/** ProseMirror JSON as Tiptap writes it; the server sanitizes it (#40). */
export type NoteBody = { type: 'doc'; content?: unknown[] } & Record<string, unknown>;

export interface NoteLink {
  id: string;
  entity_type: RecordEntity;
  record_id: string;
  name: string | null;
  deleted: boolean;
}

export interface Note {
  id: string;
  title: string | null;
  body: NoteBody;
  preview: string;
  author: string | null;
  author_id: string | null;
  links: NoteLink[];
  created_at: string;
  updated_at: string;
}

const TARGET_PARAM: Record<RecordEntity, string> = {
  company: 'company_id',
  person: 'person_id',
  deal: 'deal_id',
};

export function notesKey(slug: string, entity: RecordEntity, id: string) {
  return ['org', slug, 'notes', entity, id] as const;
}

export function useNotes(entity: RecordEntity, id: string) {
  const { organization } = useOrg();
  return useQuery({
    queryKey: notesKey(organization.slug, entity, id),
    queryFn: () =>
      api<{ notes: Note[] }>(
        orgPath(organization.slug, `/notes?${TARGET_PARAM[entity]}=${encodeURIComponent(id)}`),
      ),
    select: (data) => data.notes,
  });
}

/** After a note changes: every notes list and every timeline. */
export function useRefreshNotes() {
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'notes'] }),
      queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'timeline'] }),
    ]);
}

export function createNote(
  slug: string,
  body: {
    title: string | null;
    body: NoteBody;
    links: { entity_type: RecordEntity; id: string }[];
  },
): Promise<{ note: Note }> {
  return api(orgPath(slug, '/notes'), { method: 'POST', json: body });
}

export function saveNote(
  slug: string,
  id: string,
  changes: { title?: string | null; body?: NoteBody },
  expectedUpdatedAt: string,
): Promise<{ note: Note }> {
  return api(orgPath(slug, `/notes/${encodeURIComponent(id)}`), {
    method: 'PATCH',
    json: { ...changes, expected_updated_at: expectedUpdatedAt },
  });
}

export function deleteNote(slug: string, id: string): Promise<void> {
  return api(orgPath(slug, `/notes/${encodeURIComponent(id)}`), { method: 'DELETE' });
}

export function addNoteLink(
  slug: string,
  id: string,
  entityType: RecordEntity,
  recordId: string,
): Promise<{ note: Note }> {
  return api(orgPath(slug, `/notes/${encodeURIComponent(id)}/links`), {
    method: 'POST',
    json: { entity_type: entityType, id: recordId },
  });
}

export function removeNoteLink(slug: string, id: string, linkId: string): Promise<{ note: Note }> {
  return api(
    orgPath(slug, `/notes/${encodeURIComponent(id)}/links/${encodeURIComponent(linkId)}`),
    {
      method: 'DELETE',
    },
  );
}
