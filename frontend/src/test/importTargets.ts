import type {
  ImportEntity,
  ImportShape,
  ImportTargetField,
  ImportTargetMember,
  ImportTargets,
} from '@/api/imports';
import { SHAPE_ENTITIES } from '@/features/import/mapping/autoMap';
import { luhnValid } from '@/lib/orgNumber';

/** The server's standard targets (crm.imports.targets.STANDARD). */
const STANDARD: Record<ImportEntity, [string, ImportTargetField['type']][]> = {
  company: [
    ['name', 'text'],
    ['org_number', 'org_number'],
    ['website_url', 'url'],
    ['phone', 'phone'],
    ['address_line1', 'text'],
    ['postal_code', 'text'],
    ['city', 'text'],
    ['country', 'text'],
    ['address', 'text'],
    ['industry', 'select'],
    ['lead_source', 'select'],
    ['linkedin_url', 'url'],
    ['owner', 'owner'],
    ['description', 'longtext'],
  ],
  contact: [
    ['first_name', 'text'],
    ['last_name', 'text'],
    ['full_name', 'text'],
    ['email', 'email'],
    ['extra_email', 'email'],
    ['phone', 'phone'],
    ['mobile_phone', 'phone'],
    ['job_title', 'text'],
    ['linkedin_url', 'url'],
    ['company_name', 'text'],
    ['owner', 'owner'],
    ['description', 'longtext'],
  ],
  deal: [
    ['name', 'text'],
    ['stage_id', 'select'],
    ['amount', 'amount'],
    ['currency', 'text'],
    ['expected_close_date', 'date'],
    ['owner', 'owner'],
    ['description', 'longtext'],
  ],
};

export const STAGE_OPTIONS = [
  { value: 'stage-ny', label: 'Ny', group: 'Försäljning' },
  { value: 'stage-offert', label: 'Offert skickad', group: 'Försäljning' },
];

export const LEAD_SOURCE_OPTIONS = [
  { value: 'google', label: 'Google-sökning' },
  { value: 'tips', label: 'Tips från någon' },
  { value: 'annat', label: 'Annat' },
];

export const MEMBERS: ImportTargetMember[] = [
  { user_id: 'u1', name: 'Anna Berg', email: 'anna.berg@example.com' },
  { user_id: 'u2', name: 'Erik Lund', email: 'erik.lund@example.com' },
];

/** What `GET …/imports/targets?shape=` returns, with fictional options and members. */
export function targetsFor(shape: ImportShape, custom: ImportTargetField[] = []): ImportTargets {
  return {
    shape,
    entities: SHAPE_ENTITIES[shape].map((entity, index) => ({
      entity,
      fields: [
        ...STANDARD[entity]
          .filter(([name]) => name !== 'company_name' || shape === 'contacts')
          .map(([name, type]): ImportTargetField => {
            const field: ImportTargetField = { field: name, type, custom: false };
            if (entity === 'deal' && name === 'stage_id') field.options = STAGE_OPTIONS;
            if (entity === 'company' && name === 'lead_source') field.options = LEAD_SOURCE_OPTIONS;
            if (entity === 'company' && name === 'industry') field.options = [];
            return field;
          }),
        ...(index === 0 ? custom : []),
      ],
    })),
    members: MEMBERS,
  };
}

/** A Luhn-valid personnummer-shaped value, built at run time (none is stored in the repo). */
export function personnummer(template: string): string {
  for (let digit = 0; digit <= 9; digit += 1) {
    const candidate = template.replace('?', String(digit));
    if (luhnValid(candidate.replace(/\D/g, '').slice(-10))) return candidate;
  }
  throw new Error(template);
}
