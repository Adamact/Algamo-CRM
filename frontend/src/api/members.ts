import { useQuery } from '@tanstack/react-query';

import type { ResetLink } from '@/api/adminUsers';
import { api } from '@/lib/api';
import type { Role } from '@/org/roles';
import { orgPath, useOrg } from '@/org/useOrg';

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
  /** "Åtkomst till och med" (#32): the last day with access (YYYY-MM-DD), or null. */
  access_until: string | null;
  owned_records: number;
  is_self: boolean;
  /** The caller may make a password reset link (admins; members of this org only). */
  can_reset_password?: boolean;
  /** "Senaste överlämning" (#31): the latest handover this member received. */
  last_handover?: {
    at: string;
    from_user_id: string;
    note: string | null;
    record_count: number;
  } | null;
}

export type MemberStatus = 'active' | 'deactivated' | 'all';

export function fetchMembers(slug: string, status: MemberStatus): Promise<{ members: Member[] }> {
  return api(`${orgPath(slug, '/members')}?status=${status}`);
}

export function updateMember(
  slug: string,
  id: string,
  patch: { role?: Role; title?: string | null; access_until?: string | null },
): Promise<Member> {
  return api(orgPath(slug, `/members/${id}`), { method: 'PATCH', json: patch });
}

/** For the admin banner (#32): memberships ending within `within_days`. */
export interface MembershipExpiry {
  expiring: number;
  overdue_owners: number;
  within_days: number;
}

export function membershipExpiryKey(slug: string) {
  return ['org', slug, 'members', 'expiry'];
}

export function fetchMembershipExpiry(slug: string): Promise<MembershipExpiry> {
  return api(orgPath(slug, '/members/expiry'));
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

/** A single-use password reset link (shown once, never sent by the CRM). */
export function memberResetLink(slug: string, id: string): Promise<ResetLink> {
  return api(orgPath(slug, `/members/${id}/reset-link`), { method: 'POST' });
}

export function leaveOrganization(slug: string): Promise<{ ok: boolean }> {
  return api(orgPath(slug, '/members/leave'), { method: 'POST' });
}

/** Who can be Ansvarig: active members who can edit (Ägare, Administratör, Medlem). */
export interface AssignableMember {
  id: string;
  name: string;
  email: string;
  initials: string;
}

export function fetchAssignable(slug: string): Promise<{ members: AssignableMember[] }> {
  return api(orgPath(slug, '/members/assignable'));
}

export function assignableMembersKey(slug: string) {
  return ['org', slug, 'members', 'assignable'] as const;
}

/**
 * Who can be Ansvarig, for pickers and filters. The cache always holds the server's
 * `{ members }` response and every consumer gets the array through `select`, so two
 * components never store different shapes under the same key (#236).
 */
export function useAssignableMembers({ enabled = true }: { enabled?: boolean } = {}) {
  const { organization } = useOrg();
  return useQuery({
    queryKey: assignableMembersKey(organization.slug),
    queryFn: () => fetchAssignable(organization.slug),
    select: (data) => data.members,
    enabled,
  });
}

export function setOwner(
  slug: string,
  entityType: string,
  ids: string[],
  userId: string | null,
): Promise<{ changed: number }> {
  return api(orgPath(slug, `/records/${encodeURIComponent(entityType)}/owner`), {
    method: 'POST',
    json: { ids, user_id: userId },
  });
}
