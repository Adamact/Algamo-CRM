import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query';

import type { Tag } from '@/api/tags';
import { api } from '@/lib/api';
import { orgPath, useOrg } from '@/org/useOrg';

export interface PersonEmail {
  id: string;
  email: string;
  is_primary: boolean;
  label: 'work' | 'personal' | null;
}

export interface PersonCompany {
  id: string;
  name: string;
  /** The company is in the Papperskorg: the chip says "(borttaget)". */
  deleted: boolean;
}

export interface Person {
  id: string;
  display_name: string;
  first_name: string | null;
  last_name: string | null;
  job_title: string | null;
  company_id: string | null;
  company: PersonCompany | null;
  linkedin_url: string | null;
  phone: string | null;
  /** National format for Swedish numbers (`070-174 06 42`). */
  phone_display?: string | null;
  mobile_phone: string | null;
  mobile_phone_display?: string | null;
  outreach_status: string;
  outreach_status_changed_at: string | null;
  preferred_language: 'sv' | 'en';
  last_contacted_at: string | null;
  last_reply_at: string | null;
  description: string | null;
  owner_user_id: string | null;
  owner: { id: string; name: string; active: boolean; read_only: boolean } | null;
  emails: PersonEmail[];
  tags: Tag[];
  created_at: string;
  updated_at: string;
}

export type PersonValues = {
  /** The organization's custom fields (#47), on create: {key: value}. */
  custom_fields?: Record<string, unknown>;
  first_name: string | null;
  last_name: string | null;
  job_title: string | null;
  company_id: string | null;
  linkedin_url: string | null;
  phone: string | null;
  mobile_phone: string | null;
  outreach_status: string | null;
  preferred_language: 'sv' | 'en';
  description: string | null;
  owner_user_id: string | null;
};

/** An address in the form: `id` for a saved one, none for a new one. */
export type EmailDraft = {
  id?: string;
  email: string;
  is_primary: boolean;
  label: 'work' | 'personal' | null;
};

export interface PeoplePage {
  people: Person[];
  total: number;
  limit: number;
  offset: number;
}

export const PAGE_SIZE = 50;

function peopleKey(slug: string) {
  return ['org', slug, 'people'] as const;
}

export function usePeople(q: string, offset: number) {
  const { organization } = useOrg();
  return useQuery({
    queryKey: [...peopleKey(organization.slug), 'list', q, offset],
    queryFn: () => {
      const params = new URLSearchParams({ limit: String(PAGE_SIZE), offset: String(offset) });
      if (q.trim()) params.set('q', q.trim());
      return api<PeoplePage>(orgPath(organization.slug, `/people?${params.toString()}`));
    },
    placeholderData: keepPreviousData,
  });
}

export function useRefreshPeople() {
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  // The record table (#38) lists the same rows.
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: peopleKey(organization.slug) }),
      queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'records', 'person'] }),
    ]);
}

function personPath(slug: string, id: string, rest = ''): string {
  return orgPath(slug, `/people/${encodeURIComponent(id)}${rest}`);
}

export function createPerson(
  slug: string,
  values: PersonValues & {
    emails: Omit<EmailDraft, 'id'>[];
    /** "Skapa ändå" (#42). */
    acknowledged_duplicate_ids?: string[];
  },
): Promise<{ person: Person }> {
  return api(orgPath(slug, '/people'), { method: 'POST', json: values });
}

export function savePerson(
  slug: string,
  id: string,
  values: PersonValues,
  expectedUpdatedAt: string,
): Promise<{ person: Person }> {
  return api(personPath(slug, id), {
    method: 'PATCH',
    json: { values, expected_updated_at: expectedUpdatedAt },
  });
}

export function restorePerson(slug: string, id: string): Promise<{ person: Person }> {
  return api(personPath(slug, id, '/restore'), { method: 'POST' });
}

export function addEmail(slug: string, id: string, draft: EmailDraft): Promise<{ person: Person }> {
  return api(personPath(slug, id, '/emails'), {
    method: 'POST',
    json: { email: draft.email, label: draft.label, is_primary: draft.is_primary },
  });
}

export function updateEmail(
  slug: string,
  id: string,
  emailId: string,
  changes: Partial<Pick<EmailDraft, 'email' | 'label' | 'is_primary'>>,
): Promise<{ person: Person }> {
  return api(personPath(slug, id, `/emails/${encodeURIComponent(emailId)}`), {
    method: 'PATCH',
    json: changes,
  });
}

export function removeEmail(
  slug: string,
  id: string,
  emailId: string,
): Promise<{ person: Person }> {
  return api(personPath(slug, id, `/emails/${encodeURIComponent(emailId)}`), {
    method: 'DELETE',
  });
}

export function setPersonTag(
  slug: string,
  id: string,
  tagId: string,
  present: boolean,
): Promise<{ person: Person }> {
  return present
    ? api(personPath(slug, id, '/tags'), { method: 'POST', json: { tag_id: tagId } })
    : api(personPath(slug, id, `/tags/${encodeURIComponent(tagId)}`), { method: 'DELETE' });
}
