import { api } from '@/lib/api';
import { orgPath } from '@/org/useOrg';

/** What Claude asks for on the consent page (#391). */
export interface ConsentDetails {
  client_name: string | null;
  /** Where the browser goes afterwards (claude.ai). */
  redirect_host: string | null;
  scopes: string[];
  expires_at: string;
  /**
   * The member's organizations; `enabled`: an admin has switched Claude on there;
   * `write_available`: changes are allowed there and the member's role may write.
   */
  organizations: {
    id: string;
    slug: string;
    name: string;
    enabled: boolean;
    write_available: boolean;
  }[];
}

/** The scope that lets Claude create and change records. */
export const WRITE_SCOPE = 'crm.write';

/** One member's connection of Claude in the organization. */
export interface ClaudeGrant {
  id: string;
  user: { id: string; name: string | null };
  client_name: string;
  scopes: string[];
  created_at: string;
  last_used_at: string | null;
}

/** Inställningar → Claude: every connection for an admin, the member's own otherwise. */
export interface ClaudeOverview {
  enabled: boolean;
  /** An admin allows changes: connections allowed to write may create and change records. */
  write_enabled: boolean;
  /** The connector's address, to paste into Claude. */
  url: string;
  can_manage: boolean;
  grants: ClaudeGrant[];
}

// The request token travels in the body, so it never lands in an access log.
export function fetchConsent(request: string): Promise<ConsentDetails> {
  return api('/claude-connector/consent', { method: 'POST', json: { request } });
}

export function approveConsent(
  request: string,
  organizationId: string,
  allowWrite = false,
): Promise<{ redirect_url: string }> {
  return api('/claude-connector/consent/approve', {
    method: 'POST',
    json: { request, organization_id: organizationId, allow_write: allowWrite },
  });
}

export function denyConsent(request: string): Promise<{ redirect_url: string }> {
  return api('/claude-connector/consent/deny', { method: 'POST', json: { request } });
}

export function fetchClaudeOverview(slug: string): Promise<ClaudeOverview> {
  return api(orgPath(slug, '/claude-connector'));
}

export function setClaudeEnabled(
  slug: string,
  enabled: boolean,
): Promise<ClaudeOverview & { revoked: number }> {
  return api(orgPath(slug, '/claude-connector'), { method: 'PUT', json: { enabled } });
}

export function setClaudeWriteEnabled(
  slug: string,
  writeEnabled: boolean,
): Promise<ClaudeOverview & { revoked: number }> {
  return api(orgPath(slug, '/claude-connector'), {
    method: 'PUT',
    json: { write_enabled: writeEnabled },
  });
}

export function revokeClaudeGrant(slug: string, id: string): Promise<ClaudeOverview> {
  return api(orgPath(slug, `/claude-connector/grants/${encodeURIComponent(id)}/revoke`), {
    method: 'POST',
  });
}
