import { orgPath } from '@/org/useOrg';

/** "Ny period" (#32). */
export function newPeriodPath(slug: string): string {
  return orgPath(slug, '/settings/members/new-period');
}

/** Medlemmar, showing only the memberships that end soon (#32). */
export const EXPIRING_PARAM = 'upphor';

export function expiringMembersPath(slug: string): string {
  return `${orgPath(slug, '/settings/members')}?${EXPIRING_PARAM}=1`;
}

/** The Överlämning page of one member (#31). */
export function handoverPath(slug: string, userId: string): string {
  return orgPath(slug, `/settings/members/${userId}/handover`);
}
