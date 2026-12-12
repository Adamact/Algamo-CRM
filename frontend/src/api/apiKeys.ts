import { api } from '@/lib/api';
import { orgPath } from '@/org/useOrg';

/** An API key of the organization (#135); the key itself is never sent again. */
export interface ApiKey {
  id: string;
  name: string;
  /** The 8 characters after `algcrm_`, to tell keys apart. */
  prefix: string;
  scopes: ('read' | 'write')[];
  state: 'active' | 'expired' | 'revoked';
  expires_at: string | null;
  last_used_at: string | null;
  revoked_at: string | null;
  created_at: string;
  /** `active: false`: the creator has left; the key keeps working. */
  created_by: {
    id: string;
    name: string | null;
    active: boolean;
    /** Still an owner or admin here: false puts the key up for review. */
    can_manage_keys: boolean;
  } | null;
}

export interface ApiKeyList {
  api_keys: ApiKey[];
  /** An active key was created by someone who has left ("Granska nycklar ..."). */
  review_departed: boolean;
}

export interface NewApiKey {
  name: string;
  access: 'read' | 'read_write';
  /** "Giltig till", YYYY-MM-DD: the key works through this day. */
  valid_until?: string;
}

/** The key is in this response only. */
export interface CreatedApiKey {
  api_key: ApiKey;
  key: string;
}

export function fetchApiKeys(slug: string): Promise<ApiKeyList> {
  return api(orgPath(slug, '/settings/api-keys'));
}

export function createApiKey(slug: string, body: NewApiKey): Promise<CreatedApiKey> {
  return api(orgPath(slug, '/settings/api-keys'), { method: 'POST', json: { ...body } });
}

export function revokeApiKey(slug: string, id: string): Promise<{ api_key: ApiKey }> {
  return api(orgPath(slug, `/settings/api-keys/${encodeURIComponent(id)}/revoke`), {
    method: 'POST',
  });
}
