import { api } from '@/lib/api';
import { orgPath } from '@/org/useOrg';

/** Inställningar → Arbetsdagar and → Uppföljning (#86). */

export const AFTON_KEYS = [
  'trettondagsafton',
  'valborgsmassoafton',
  'midsommarafton',
  'allhelgonaafton',
  'julafton',
  'nyarsafton',
] as const;
export type AftonKey = (typeof AFTON_KEYS)[number];
export type AftonRule = 'working' | 'non_working';

interface UserRef {
  id: string;
  name: string;
}

export interface CalendarSettings {
  /** null until the organization first saves (the defaults apply). */
  id: string | null;
  time_zone: string;
  working_weekdays: number[];
  afton_rules: Record<AftonKey, AftonRule>;
  updated_at: string | null;
  updated_by: UserRef | null;
  can_edit: boolean;
}

export interface NonWorkingRange {
  id: string;
  start_date: string;
  end_date: string;
  label: string;
  deleted_at: string | null;
}

// A type alias, not an interface: the API client takes it as a JSON body.
export type RangeInput = {
  start_date: string;
  end_date: string;
  label: string;
};

export interface Holiday {
  date: string;
  key: string;
  kind: 'public' | 'afton';
  is_working: boolean;
}

// A type alias, not an interface: the API client takes it as a JSON body.
export type FollowUpRules = {
  auto_follow_up_enabled: boolean;
  first_wait_working_days: number;
  next_wait_working_days: number;
  max_attempts: number;
  reply_scope: 'person' | 'company';
  auto_create_for: 'crm_outreach' | 'all_sent_to_contacts';
  default_owner: 'sender' | 'record_owner';
};

export interface FollowUpSettings extends FollowUpRules {
  id: string | null;
  stop_stage_ids: string[];
  updated_at: string | null;
  updated_by: UserRef | null;
  can_edit: boolean;
}

export interface FollowUpPreview {
  sent_on: string;
  due_on: string;
  first_wait_working_days: number;
  auto_follow_up_enabled: boolean;
}

export function calendarSettingsKey(slug: string) {
  return ['org', slug, 'settings', 'calendar'] as const;
}

export function followUpSettingsKey(slug: string) {
  return ['org', slug, 'settings', 'follow-ups'] as const;
}

export function fetchCalendarSettings(slug: string): Promise<CalendarSettings> {
  return api(orgPath(slug, '/settings/calendar'));
}

export function saveCalendarSettings(
  slug: string,
  body: {
    working_weekdays: number[];
    afton_rules: Record<AftonKey, AftonRule>;
    expected_updated_at: string | null;
  },
): Promise<CalendarSettings> {
  return api(orgPath(slug, '/settings/calendar'), { method: 'PUT', json: body });
}

export function fetchRanges(
  slug: string,
  includeDeleted: boolean,
): Promise<{ ranges: NonWorkingRange[] }> {
  const query = includeDeleted ? '?include_deleted=true' : '';
  return api(`${orgPath(slug, '/settings/calendar/ranges')}${query}`);
}

export function createRange(slug: string, body: RangeInput): Promise<{ range: NonWorkingRange }> {
  return api(orgPath(slug, '/settings/calendar/ranges'), { method: 'POST', json: body });
}

export function updateRange(
  slug: string,
  id: string,
  body: RangeInput,
): Promise<{ range: NonWorkingRange }> {
  return api(orgPath(slug, `/settings/calendar/ranges/${id}`), { method: 'PATCH', json: body });
}

export function deleteRange(slug: string, id: string): Promise<void> {
  return api(orgPath(slug, `/settings/calendar/ranges/${id}`), { method: 'DELETE' });
}

export function restoreRange(slug: string, id: string): Promise<{ range: NonWorkingRange }> {
  return api(orgPath(slug, `/settings/calendar/ranges/${id}/restore`), { method: 'POST' });
}

export function fetchHolidays(
  slug: string,
  year: number,
): Promise<{ year: number; holidays: Holiday[] }> {
  return api(`${orgPath(slug, '/calendar/holidays')}?year=${year}`);
}

export function fetchFollowUpSettings(slug: string): Promise<FollowUpSettings> {
  return api(orgPath(slug, '/settings/follow-ups'));
}

export function saveFollowUpSettings(
  slug: string,
  body: FollowUpRules & { stop_stage_ids: string[]; expected_updated_at: string | null },
): Promise<FollowUpSettings> {
  return api(orgPath(slug, '/settings/follow-ups'), { method: 'PUT', json: body });
}

export function fetchFollowUpPreview(slug: string): Promise<FollowUpPreview> {
  return api(orgPath(slug, '/settings/follow-ups/preview'));
}
