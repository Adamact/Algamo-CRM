import type { Invitation } from '@/api/invitations';
import { api } from '@/lib/api';
import type { Role } from '@/org/roles';

/** Platform admin only; everyone else gets 404 from these endpoints. */
export interface AdminUserMembership {
  organization_id: string;
  organization_name: string;
  organization_slug: string;
  role: Role;
  status: 'active' | 'deactivated';
}

export interface AdminUser {
  id: string;
  email: string;
  name: string;
  active: boolean;
  has_password: boolean;
  has_microsoft: boolean;
  /** Signs in with Google (#124). */
  has_google: boolean;
  last_login_at: string | null;
  created_at: string;
  memberships: AdminUserMembership[];
}

export interface AdminInvitationBody {
  email: string;
  role: Role;
  message?: string;
  require_email_match: boolean;
  replace?: boolean;
}

/** The link is in this response only; the CRM never sends it (R1). */
export interface AdminCreatedInvitation {
  invitation: Invitation;
  url: string;
  organization: { id: string; name: string; slug: string; time_zone: string };
}

/** A single-use password reset link, shown once. */
export interface ResetLink {
  url: string;
  expires_in_minutes: number;
}

export function fetchAdminUsers(): Promise<{ users: AdminUser[] }> {
  return api('/admin/users');
}

export function adminInvite(
  organizationId: string,
  body: AdminInvitationBody,
): Promise<AdminCreatedInvitation> {
  return api(`/admin/organizations/${organizationId}/invitations`, {
    method: 'POST',
    json: { ...body },
  });
}

export function adminResetLink(userId: string): Promise<ResetLink> {
  return api(`/admin/users/${userId}/reset-link`, { method: 'POST' });
}

export function adminSetUserActive(userId: string, active: boolean): Promise<{ ok: boolean }> {
  return api(`/admin/users/${userId}/${active ? 'reactivate' : 'deactivate'}`, {
    method: 'POST',
  });
}
