import type { TFunction } from 'i18next';

/**
 * System-defined values (#134): the pipelines, stages and select options a template seeded
 * in a new organization carry a `system_key` and are shown through the translation
 * `systemValues.<system_key>` until someone renames them. The stored text is the fallback
 * (an unknown key, or a row with no key: exactly as typed).
 */
export function systemLabel(
  t: TFunction,
  systemKey: string | null | undefined,
  stored: string,
): string {
  if (!systemKey) return stored;
  return t(`systemValues.${systemKey}`, { defaultValue: stored });
}

interface Named {
  name: string;
  system_key?: string | null;
}

/** A stage or pipeline with its name in the UI language. */
export function localizeNamed<T extends Named>(t: TFunction, row: T): T {
  return row.system_key ? { ...row, name: systemLabel(t, row.system_key, row.name) } : row;
}

/** A pipeline and its stages, named in the UI language. */
export function localizePipeline<S extends Named, P extends Named & { stages: S[] }>(
  t: TFunction,
  pipeline: P,
): P {
  return { ...localizeNamed(t, pipeline), stages: pipeline.stages.map((s) => localizeNamed(t, s)) };
}

interface Labelled {
  label?: string;
  system_key?: string | null;
}

/** A select option with its label in the UI language. */
export function localizeOption<T extends Labelled>(t: TFunction, option: T): T {
  return option.system_key && option.label !== undefined
    ? { ...option, label: systemLabel(t, option.system_key, option.label) }
    : option;
}

/**
 * Every `systemValues` key, so the catalogue check sees them used. The backend test
 * `test_system_values.py` checks that each seeded `system_key` has its translation.
 */
export const SYSTEM_VALUE_KEYS = [
  'systemValues.options.company.industry.construction',
  'systemValues.options.company.industry.manufacturing',
  'systemValues.options.company.industry.other',
  'systemValues.options.company.industry.property',
  'systemValues.options.company.industry.services',
  'systemValues.options.company.industry.transport',
  'systemValues.options.company.industry.wholesale',
  'systemValues.options.company.lead_source.ai_assistant',
  'systemValues.options.company.lead_source.event',
  'systemValues.options.company.lead_source.fortnox_marketplace',
  'systemValues.options.company.lead_source.google_search',
  'systemValues.options.company.lead_source.linkedin',
  'systemValues.options.company.lead_source.other',
  'systemValues.options.company.lead_source.own_research',
  'systemValues.options.company.lead_source.previous_season',
  'systemValues.options.company.lead_source.referral',
  'systemValues.options.company.status.customer',
  'systemValues.options.company.status.former_customer',
  'systemValues.options.company.status.former_sponsor',
  'systemValues.options.company.status.lead',
  'systemValues.options.company.status.not_relevant',
  'systemValues.options.company.status.partner',
  'systemValues.options.company.status.possible_customer',
  'systemValues.options.company.status.potential',
  'systemValues.options.company.status.prospect',
  'systemValues.options.company.status.sponsor',
  'systemValues.options.person.outreach_status.contacted',
  'systemValues.options.person.outreach_status.customer',
  'systemValues.options.person.outreach_status.demo_done',
  'systemValues.options.person.outreach_status.meeting_booked',
  'systemValues.options.person.outreach_status.not_contacted',
  'systemValues.options.person.outreach_status.not_interested',
  'systemValues.options.person.outreach_status.quote_sent',
  'systemValues.options.person.outreach_status.replied',
  'systemValues.options.person.outreach_status.sponsor',
  'systemValues.pipelines.empty',
  'systemValues.pipelines.sales_b2b',
  'systemValues.pipelines.sponsorship',
  'systemValues.stages.agreement_signed',
  'systemValues.stages.contacted',
  'systemValues.stages.declined',
  'systemValues.stages.demo_done',
  'systemValues.stages.in_progress',
  'systemValues.stages.lost',
  'systemValues.stages.meeting',
  'systemValues.stages.meeting_booked',
  'systemValues.stages.negotiation',
  'systemValues.stages.new',
  'systemValues.stages.new_lead',
  'systemValues.stages.proposal_sent',
  'systemValues.stages.quote_sent',
  'systemValues.stages.to_contact',
  'systemValues.stages.won',
] as const;
