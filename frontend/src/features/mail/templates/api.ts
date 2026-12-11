import { useQuery, useQueryClient } from '@tanstack/react-query';

import { fetchMembers } from '@/api/members';
import { api } from '@/lib/api';
import { orgPath, useOrg } from '@/org/useOrg';

/**
 * The E-postmallar API (#72) for the settings page (#73). The page never renders a
 * template itself: the preview always comes from the server. #92 extends the editor
 * through these hooks.
 */
/** `quote` and `quote_reminder`: **Offert** and **Påminnelse om offert** (#121). */
export type TemplatePurpose =
  'outreach' | 'follow_up' | 'reply' | 'other' | 'quote' | 'quote_reminder';
export type TemplateLanguage = 'sv' | 'en';

export const PURPOSES: TemplatePurpose[] = [
  'outreach',
  'follow_up',
  'reply',
  'other',
  'quote',
  'quote_reminder',
];
export const LANGUAGES: TemplateLanguage[] = ['sv', 'en'];
/** **Används för uppföljning nr** (#92): a follow-up template for one attempt, 1–10. */
export const ATTEMPT_NUMBERS = Array.from({ length: 10 }, (_, index) => index + 1);

export interface EmailTemplate {
  id: string;
  name: string;
  purpose: TemplatePurpose;
  /** Follow-up templates only (#92): the attempt it is for; null for every attempt. */
  attempt_number: number | null;
  language: TemplateLanguage;
  subject: string;
  body: string;
  is_default: boolean;
  created_at: string;
  updated_at: string;
  updated_by_user_id: string | null;
  deleted_at: string | null;
}

export type TemplateValues = Pick<
  EmailTemplate,
  'name' | 'purpose' | 'attempt_number' | 'language' | 'subject' | 'body' | 'is_default'
>;

export interface TemplateVariable {
  key: string;
  label_sv: string;
  label_en: string;
}

export interface UnknownVariable {
  key: string;
  suggestion: string | null;
  part: 'subject' | 'body';
  position: number;
}

export interface TemplatePreviewData {
  subject: string;
  body_text: string;
  body_html: string;
  missing: string[];
  unknown: UnknownVariable[];
}

const base = (slug: string) => orgPath(slug, '/email-templates');

export const templatesKey = (slug: string) => ['org', slug, 'email-templates'] as const;

export function useTemplates(includeDeleted: boolean) {
  const { organization } = useOrg();
  return useQuery({
    queryKey: [...templatesKey(organization.slug), 'list', includeDeleted],
    queryFn: () =>
      api<{ templates: EmailTemplate[] }>(
        `${base(organization.slug)}${includeDeleted ? '?include_deleted=true' : ''}`,
      ).then((data) => data.templates),
  });
}

export function useTemplateVariables() {
  const { organization } = useOrg();
  return useQuery({
    queryKey: [...templatesKey(organization.slug), 'variables'],
    queryFn: () =>
      api<{ variables: TemplateVariable[] }>(`${base(organization.slug)}/variables`).then(
        (data) => data.variables,
      ),
    staleTime: Infinity,
  });
}

/** "Ändrad av": member names by user id (deactivated members included). */
export function useMemberNames() {
  const { organization, permissions } = useOrg();
  return useQuery({
    queryKey: ['org', organization.slug, 'members', 'names'],
    queryFn: () =>
      fetchMembers(organization.slug, 'all').then(
        (data) => new Map(data.members.map((member) => [member.user_id, member.name])),
      ),
    enabled: permissions.includes('members.read'),
  });
}

export function useRefreshTemplates() {
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: templatesKey(organization.slug) });
}

/** A new template: `attempt_number` is sent for follow-up templates only (#92). */
export type NewTemplateValues = Omit<TemplateValues, 'attempt_number'> & {
  attempt_number?: number | null;
};

export function createTemplate(slug: string, values: NewTemplateValues) {
  return api<{ template: EmailTemplate }>(base(slug), { method: 'POST', json: values });
}

export function saveTemplate(
  slug: string,
  id: string,
  values: Partial<TemplateValues>,
  expectedUpdatedAt: string,
) {
  return api<{ template: EmailTemplate }>(`${base(slug)}/${id}`, {
    method: 'PATCH',
    json: { ...values, expected_updated_at: expectedUpdatedAt },
  });
}

export function deleteTemplate(slug: string, id: string) {
  return api<void>(`${base(slug)}/${id}`, { method: 'DELETE' });
}

export function restoreTemplate(slug: string, id: string) {
  return api<{ template: EmailTemplate }>(`${base(slug)}/${id}/restore`, { method: 'POST' });
}

export function duplicateTemplate(slug: string, id: string) {
  return api<{ template: EmailTemplate }>(`${base(slug)}/${id}/duplicate`, { method: 'POST' });
}

export function previewTemplate(
  slug: string,
  input: {
    subject: string;
    body: string;
    contact_id?: string | null;
    deal_id?: string | null;
    /** The template's language and attempt, for the follow-up variables (#92). */
    language?: TemplateLanguage;
    attempt_number?: number | null;
  },
) {
  return api<TemplatePreviewData>(`${base(slug)}/preview`, {
    method: 'POST',
    json: {
      subject: input.subject,
      body: input.body,
      contact_id: input.contact_id ?? null,
      deal_id: input.deal_id ?? null,
      ...(input.language ? { language: input.language } : {}),
      ...(input.attempt_number ? { attempt_number: input.attempt_number } : {}),
    },
  });
}
