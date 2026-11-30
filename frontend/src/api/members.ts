import { api } from '@/lib/api';
import type { Role } from '@/org/roles';
import { orgPath } from '@/org/useOrg';

export interface Member {
  id: string;
  user_id: string;
  name: string;
  email: string;
  title: string | null;
  role: Role;
  status: 'active' | 'deactivated';
  joined_at: string;
  last_seen_at: string | null;
  previous_role: Role | null;
  owned_records: number;
  is_self: boolean;
}

export type MemberStatus = 'active' | 'deactivated' | 'all';

export function fetchMembers(slug: string, status: MemberStatus): Promise<{ members: Member[] }> {
  return api(`${orgPath(slug, '/members')}?status=${status}`);
}

export function updateMember(
  slug: string,
  id: string,
  patch: { role?: Role; title?: string | null },
): Promise<Member> {
  return api(orgPath(slug, `/members/${id}`), { method: 'PATCH', json: patch });
}

export function deactivateMember(slug: string, id: string): Promise<{ ok: boolean }> {
  return api(orgPath(slug, `/members/${id}/deactivate`), { method: 'POST' });
}

export function reactivateMember(slug: string, id: string, role?: Role): Promise<{ ok: boolean }> {
  return api(orgPath(slug, `/members/${id}/reactivate`), {
    method: 'POST',
    json: role ? { role } : {},
  });
}

export function leaveOrganization(slug: string): Promise<{ ok: boolean }> {
  return api(orgPath(slug, '/members/leave'), { method: 'POST' });
}
