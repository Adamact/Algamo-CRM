import { api } from '@/lib/api';
import type { Role } from '@/org/roles';
import { orgPath } from '@/org/useOrg';

export interface Invitation {
  id: string;
  email: string;
  role: Role;
  message: string | null;
  require_email_match: boolean;
  expires_at: string;
  created_at: string;
  created_by: { id: string; name: string; active: boolean } | null;
  state: 'pending' | 'expired' | 'revoked' | 'accepted';
}

/** The link is in this response only; it is never sent again. */
export interface InvitationWithLink {
  invitation: Invitation;
  url: string;
}

export interface NewInvitation {
  email: string;
  role: Role;
  message?: string;
  require_email_match: boolean;
  replace?: boolean;
}

export function createInvitation(slug: string, body: NewInvitation): Promise<InvitationWithLink> {
  return api(orgPath(slug, '/invitations'), { method: 'POST', json: { ...body } });
}

export type BulkSkipReason =
  'invalid' | 'duplicate' | 'already_member' | 'pending_invitation' | 'too_many_invitations';

/** "Ny period" (#32): the links are in this response only. */
export interface BulkInvitationResult {
  created: InvitationWithLink[];
  skipped: { email: string; reason: BulkSkipReason }[];
}

export function createInvitationsBulk(
  slug: string,
  body: { emails: string[]; role: Role; message?: string },
): Promise<BulkInvitationResult> {
  return api(orgPath(slug, '/invitations/bulk'), { method: 'POST', json: { ...body } });
}

export function fetchInvitations(slug: string): Promise<{ invitations: Invitation[] }> {
  return api(orgPath(slug, '/invitations'));
}

export function rotateInvitation(slug: string, id: string): Promise<InvitationWithLink> {
  return api(orgPath(slug, `/invitations/${id}/rotate`), { method: 'POST' });
}

export function revokeInvitation(slug: string, id: string): Promise<{ invitation: Invitation }> {
  return api(orgPath(slug, `/invitations/${id}/revoke`), { method: 'POST' });
}
