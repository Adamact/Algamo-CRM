import type { Person } from '@/api/people';
import { api } from '@/lib/api';
import { orgPath } from '@/org/useOrg';

/** The contact fields the signature parser fills (#65). */
export interface QuickContact {
  first_name?: string;
  last_name?: string;
  job_title?: string;
  email?: string;
  phone?: string;
  mobile_phone?: string;
  linkedin_url?: string;
}

export interface QuickCompany {
  name?: string;
  org_number?: string;
  domain?: string;
  website_url?: string;
  address_line1?: string;
  postal_code?: string;
  city?: string;
  linkedin_url?: string;
}

export interface QuickParse {
  contact: QuickContact;
  company: QuickCompany;
  /** "contact.job_title", "company.name": shown as "Kontrollera". */
  check: string[];
  existing_person: { id: string; name: string; reason: 'email' | 'linkedin_url' } | null;
  company_match: { id: string; name: string } | null;
}

export interface QuickSave {
  contact: QuickContact;
  company_mode: 'existing' | 'new' | 'none';
  company_id?: string | null;
  company?: QuickCompany;
  update_person_id?: string | null;
  save_note?: boolean;
  text?: string;
  acknowledged_duplicate_ids?: string[];
}

/** Parse pasted text in memory on the CRM's own API; nothing is stored. */
export function parseQuickAdd(slug: string, text: string): Promise<QuickParse> {
  return api(orgPath(slug, '/quick-add/parse'), { method: 'POST', json: { text } });
}

export function saveQuickAdd(slug: string, body: QuickSave): Promise<{ person: Person }> {
  return api(orgPath(slug, '/quick-add/save'), {
    method: 'POST',
    json: body as unknown as Record<string, unknown>,
  });
}
