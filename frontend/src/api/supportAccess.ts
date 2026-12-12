import { api } from '@/lib/api';
import { orgPath } from '@/org/useOrg';

/** "Endast läsa" or "Läsa och ändra" (#33). */
export type SupportLevel = 'read_only' | 'read_write';

/** Catalog keys, spelled out so the i18n check sees them. */
export const SUPPORT_LEVEL_KEYS = {
  read_only: 'support.levels.read_only',
  read_write: 'support.levels.read_write',
} as const;

export const SUPPORT_STATUS_KEYS = {
  active: 'support.status.active',
  expired: 'support.status.expired',
  revoked: 'support.status.revoked',
} as const;

export interface SupportPerson {
  id: string;
  name: string | null;
}

export interface SupportGrant {
  id: string;
  granted_to: SupportPerson;
  granted_by: SupportPerson;
  level: SupportLevel;
  reason: string;
  starts_at: string;
  expires_at: string;
  revoked_at: string | null;
  revoked_by: SupportPerson | null;
  /** When the platform admin first used the grant. */
  session_started_at: string | null;
  status: 'active' | 'expired' | 'revoked';
}

export interface SupportAccessPage {
  grants: SupportGrant[];
  /** Who access can be granted to (PLATFORM_ADMIN_USER_IDS). */
  platform_admins: SupportPerson[];
  durations: number[];
  default_hours: number;
  /** Owners only (`support.grant`); admins see the list. */
  can_grant: boolean;
}

export type SupportGrantInput = {
  granted_to_user_id: string | null;
  level: SupportLevel;
  hours: number;
  reason: string;
};

export const supportAccessKey = (slug: string) => ['org', slug, 'support-access'] as const;

export function fetchSupportAccess(slug: string): Promise<SupportAccessPage> {
  return api(orgPath(slug, '/support-access'));
}

export function grantSupportAccess(
  slug: string,
  body: SupportGrantInput,
): Promise<{ grant: SupportGrant }> {
  return api(orgPath(slug, '/support-access'), { method: 'POST', json: body });
}

export function revokeSupportAccess(slug: string, id: string): Promise<{ grant: SupportGrant }> {
  return api(orgPath(slug, `/support-access/${encodeURIComponent(id)}/revoke`), {
    method: 'POST',
  });
}
