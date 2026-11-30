import { api } from '@/lib/api';
import type { Role } from '@/org/roles';

export interface InvitationInfo {
  organization: { name: string; slug: string };
  role: Role;
  email: string;
  require_email_match: boolean;
  microsoft: boolean;
}

function path(token: string, rest = ''): string {
  return `/invitations/${encodeURIComponent(token)}${rest}`;
}

export function fetchInvitation(token: string): Promise<InvitationInfo> {
  return api(path(token));
}

export function acceptInvitation(
  token: string,
): Promise<{ organization_slug: string; already_member: boolean }> {
  return api(path(token, '/accept'), { method: 'POST' });
}

export function registerAndJoin(
  token: string,
  body: { display_name: string; password: string },
): Promise<{ organization_slug: string }> {
  return api(path(token, '/register'), { method: 'POST', json: body });
}

/** A full-page navigation: the server redirects to Microsoft. */
export function microsoftJoinUrl(token: string): string {
  return `/api${path(token, '/microsoft')}`;
}

export function resetPassword(token: string, password: string): Promise<void> {
  return api(`/auth/password-reset/${encodeURIComponent(token)}`, {
    method: 'POST',
    json: { password },
  });
}

/** The invite page keeps its token here while the browser visits Microsoft. */
export const INVITE_TOKEN_KEY = 'crm.invite.token';
