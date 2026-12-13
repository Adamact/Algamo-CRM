import { api } from '@/lib/api';

/** The signed-in user's own sessions (#107); nobody else's are reachable. */
export interface UserSession {
  id: string;
  auth_method: 'password' | 'microsoft' | 'google' | 'test';
  user_agent: string | null;
  created_at: string;
  last_seen_at: string;
  /** This browser's session ("Den här enheten"). */
  current: boolean;
}

export function fetchMySessions(): Promise<{ sessions: UserSession[] }> {
  return api('/me/sessions');
}

export function revokeSession(id: string): Promise<void> {
  return api(`/me/sessions/${encodeURIComponent(id)}`, { method: 'DELETE' });
}

export function revokeOtherSessions(): Promise<{ revoked: number }> {
  return api('/me/sessions/revoke-others', { method: 'POST' });
}
