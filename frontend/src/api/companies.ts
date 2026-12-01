import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import type { Tag } from '@/api/tags';
import { api } from '@/lib/api';
import { orgPath, useOrg } from '@/org/useOrg';

export interface CompanyOwner {
  id: string;
  name: string;
  active: boolean;
  read_only: boolean;
}

export interface Company {
  id: string;
  name: string;
  org_number: string | null;
  org_number_formatted: string | null;
  domain: string | null;
  website_url: string | null;
  industry: string | null;
  status: string;
  lead_source: string | null;
  lead_source_detail: string | null;
  phone: string | null;
  phone_display: string | null;
  address_line1: string | null;
  address_line2: string | null;
  postal_code: string | null;
  city: string | null;
  country: string;
  linkedin_url: string | null;
  description: string | null;
  owner_user_id: string | null;
  owner: CompanyOwner | null;
  tags: Tag[];
  created_at: string;
  updated_at: string;
}

/** The fields the form edits (everything but ids, tags and timestamps). */
export type CompanyValues = {
  name: string;
  org_number: string | null;
  domain: string | null;
  website_url: string | null;
  industry: string | null;
  status: string | null;
  lead_source: string | null;
  lead_source_detail: string | null;
  phone: string | null;
  address_line1: string | null;
  address_line2: string | null;
  postal_code: string | null;
  city: string | null;
  country: string;
  linkedin_url: string | null;
  description: string | null;
  owner_user_id: string | null;
};

export interface CompanyPage {
  companies: Company[];
  total: number;
  limit: number;
  offset: number;
}

export const PAGE_SIZE = 50;

function companiesKey(slug: string) {
  return ['org', slug, 'companies'] as const;
}

export function useCompanies(q: string, offset: number) {
  const { organization } = useOrg();
  return useQuery({
    queryKey: [...companiesKey(organization.slug), 'list', q, offset],
    queryFn: () => {
      const params = new URLSearchParams({ limit: String(PAGE_SIZE), offset: String(offset) });
      if (q.trim()) params.set('q', q.trim());
      return api<CompanyPage>(orgPath(organization.slug, `/companies?${params.toString()}`));
    },
    placeholderData: keepPreviousData,
  });
}

/** Invalidate every company query of the organization (after a write or an undo). */
export function useRefreshCompanies() {
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  // The record table (#38) lists the same rows.
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: companiesKey(organization.slug) }),
      queryClient.invalidateQueries({ queryKey: ['org', organization.slug, 'records', 'company'] }),
    ]);
}

export function createCompany(
  slug: string,
  values: CompanyValues & {
    /** The organization's custom fields (#47): {key: value}. */
    custom_fields?: Record<string, unknown>;
    confirm_personal_number?: boolean;
    /** "Skapa ändå" (#42). */
    acknowledged_duplicate_ids?: string[];
  },
): Promise<{ company: Company }> {
  return api(orgPath(slug, '/companies'), { method: 'POST', json: values });
}

export function saveCompany(
  slug: string,
  id: string,
  values: CompanyValues,
  expectedUpdatedAt: string,
  confirmPersonalNumber = false,
): Promise<{ company: Company }> {
  return api(orgPath(slug, `/companies/${encodeURIComponent(id)}`), {
    method: 'PATCH',
    json: {
      values,
      expected_updated_at: expectedUpdatedAt,
      confirm_personal_number: confirmPersonalNumber,
    },
  });
}

export function restoreCompany(slug: string, id: string): Promise<{ company: Company }> {
  return api(orgPath(slug, `/companies/${encodeURIComponent(id)}/restore`), { method: 'POST' });
}

export function setCompanyTag(
  slug: string,
  id: string,
  tagId: string,
  present: boolean,
): Promise<{ company: Company }> {
  const base = orgPath(slug, `/companies/${encodeURIComponent(id)}/tags`);
  return present
    ? api(base, { method: 'POST', json: { tag_id: tagId } })
    : api(`${base}/${encodeURIComponent(tagId)}`, { method: 'DELETE' });
}

export function useSetCompanyTag(companyId: string) {
  const { organization } = useOrg();
  const refresh = useRefreshCompanies();
  return useMutation({
    mutationFn: ({ tagId, present }: { tagId: string; present: boolean }) =>
      setCompanyTag(organization.slug, companyId, tagId, present),
    onSuccess: refresh,
  });
}
