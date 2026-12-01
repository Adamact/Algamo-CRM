import { orgPath } from '@/org/useOrg';

/** The Överlämning page of one member (#31). */
export function handoverPath(slug: string, userId: string): string {
  return orgPath(slug, `/settings/members/${userId}/handover`);
}
