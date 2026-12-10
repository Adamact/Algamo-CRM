import type { ImportEntity, ImportShape, ImportTargetField, ImportTargets } from '@/api/imports';

import type { ColumnTarget } from './autoMap';

/** The target select's groups, in this order, filtered by the shape's entities. */
export const GROUP_ORDER: readonly ImportEntity[] = ['company', 'contact', 'deal'];

export const GROUP_LABELS = {
  company: 'imports.map.groups.company',
  contact: 'imports.map.groups.contact',
  deal: 'imports.map.groups.deal',
} as const satisfies Record<ImportEntity, string>;

const COMPANY_FIELDS = {
  name: 'imports.map.fields.company.name',
  org_number: 'imports.map.fields.company.org_number',
  website_url: 'imports.map.fields.company.website_url',
  phone: 'imports.map.fields.company.phone',
  address_line1: 'imports.map.fields.company.address_line1',
  postal_code: 'imports.map.fields.company.postal_code',
  city: 'imports.map.fields.company.city',
  country: 'imports.map.fields.company.country',
  address: 'imports.map.fields.company.address',
  industry: 'imports.map.fields.company.industry',
  lead_source: 'imports.map.fields.company.lead_source',
  linkedin_url: 'imports.map.fields.company.linkedin_url',
  owner: 'imports.map.fields.company.owner',
  description: 'imports.map.fields.company.description',
} as const;

const CONTACT_FIELDS = {
  first_name: 'imports.map.fields.contact.first_name',
  last_name: 'imports.map.fields.contact.last_name',
  full_name: 'imports.map.fields.contact.full_name',
  email: 'imports.map.fields.contact.email',
  extra_email: 'imports.map.fields.contact.extra_email',
  phone: 'imports.map.fields.contact.phone',
  mobile_phone: 'imports.map.fields.contact.mobile_phone',
  job_title: 'imports.map.fields.contact.job_title',
  linkedin_url: 'imports.map.fields.contact.linkedin_url',
  company_name: 'imports.map.fields.contact.company_name',
  owner: 'imports.map.fields.contact.owner',
  description: 'imports.map.fields.contact.description',
} as const;

const DEAL_FIELDS = {
  name: 'imports.map.fields.deal.name',
  stage_id: 'imports.map.fields.deal.stage_id',
  amount: 'imports.map.fields.deal.amount',
  currency: 'imports.map.fields.deal.currency',
  expected_close_date: 'imports.map.fields.deal.expected_close_date',
  owner: 'imports.map.fields.deal.owner',
  description: 'imports.map.fields.deal.description',
} as const;

type FieldLabelKey =
  | (typeof COMPANY_FIELDS)[keyof typeof COMPANY_FIELDS]
  | (typeof CONTACT_FIELDS)[keyof typeof CONTACT_FIELDS]
  | (typeof DEAL_FIELDS)[keyof typeof DEAL_FIELDS];

const FIELD_LABELS: Record<ImportEntity, Readonly<Record<string, FieldLabelKey>>> = {
  company: COMPANY_FIELDS,
  contact: CONTACT_FIELDS,
  deal: DEAL_FIELDS,
};

export const REQUIRED_MESSAGES = {
  companies: 'imports.map.required.companies',
  contacts: 'imports.map.required.contacts',
  contacts_with_company: 'imports.map.required.contacts',
  deals_with_company_contact: 'imports.map.required.deals',
} as const satisfies Record<ImportShape, string>;

export const STATUS_LABELS = {
  auto: 'imports.map.status.auto',
  manual: 'imports.map.status.manual',
  ignored: 'imports.map.status.ignored',
} as const;

export type ColumnStatus = keyof typeof STATUS_LABELS;

type Translate = (key: FieldLabelKey | (typeof GROUP_LABELS)[ImportEntity]) => string;

/** "Namn", or a custom field's own label. */
export function fieldLabel(entity: ImportEntity, field: ImportTargetField, t: Translate): string {
  if (field.custom) return field.label ?? field.field;
  const key = FIELD_LABELS[entity][field.field];
  return key ? t(key) : field.field;
}

/** The stored column names the import writes under another name (#60). */
const STORED_AS: Record<string, string> = {
  owner_user_id: 'owner',
  company_id: 'company_name',
};

/**
 * "Telefon": the label of a field as the import stored it (#61), e.g. in
 * `previous_values`. Custom fields (`cf_<key>`) show their key.
 */
export function storedFieldLabel(entity: ImportEntity, stored: string, t: Translate): string {
  if (stored.startsWith('cf_')) return stored.slice(3);
  const key = FIELD_LABELS[entity][STORED_AS[stored] ?? stored];
  return key ? t(key) : stored;
}

/** "Namn (Företag)": a target with its group, for messages that name it. */
export function targetLabel(
  targets: ImportTargets,
  target: ColumnTarget,
  t: Translate,
  other: { note: string; ignore: string },
): string {
  if (target.kind !== 'field') return other[target.kind];
  const field = targets.entities
    .find((item) => item.entity === target.entity)
    ?.fields.find((item) => item.field === target.field);
  const name = field ? fieldLabel(target.entity, field, t) : target.field;
  return `${name} (${t(GROUP_LABELS[target.entity])})`;
}
