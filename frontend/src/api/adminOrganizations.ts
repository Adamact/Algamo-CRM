import { api } from '@/lib/api';

/** Platform admin only (#28); everyone else gets 404 from these endpoints. */
export interface AdminOrganization {
  id: string;
  name: string;
  slug: string;
  kind: OrganizationKind;
  default_locale: 'sv' | 'en';
  active_members: number;
  created_at: string;
  archived: boolean;
}

export type OrganizationKind = 'company' | 'association' | 'other';
export type OrganizationTemplate = 'sales_b2b' | 'sponsorship' | 'empty';

export interface NewOrganization {
  name: string;
  slug: string;
  kind: OrganizationKind;
  locale: 'sv' | 'en';
  template: OrganizationTemplate;
  owner_email: string | null;
  admin_is_owner: boolean;
}

export interface CreatedOrganization {
  organization: {
    id: string;
    name: string;
    slug: string;
    kind: OrganizationKind;
    default_locale: 'sv' | 'en';
    template: OrganizationTemplate;
  };
  owner_membership: boolean;
  /** The first owner's invitation link: shown once, never sent by the CRM (R1). */
  invitation: {
    id: string;
    email: string;
    role: 'owner';
    expires_at: string;
    url: string;
  } | null;
}

export interface SlugCheck {
  slug: string;
  available: boolean;
  reason: 'slug_invalid' | 'slug_reserved' | 'slug_taken' | null;
}

export function fetchAdminOrganizations(): Promise<{ organizations: AdminOrganization[] }> {
  return api('/admin/organizations');
}

/** With `name` only: a suggested slug; with `slug`: whether it is free. */
export function checkSlug(query: { slug?: string; name?: string }): Promise<SlugCheck> {
  const params = new URLSearchParams();
  if (query.slug) params.set('slug', query.slug);
  if (query.name) params.set('name', query.name);
  return api(`/admin/organizations/slug-availability?${params.toString()}`);
}

export function createOrganization(body: NewOrganization): Promise<CreatedOrganization> {
  return api('/admin/organizations', { method: 'POST', json: { ...body } });
}
