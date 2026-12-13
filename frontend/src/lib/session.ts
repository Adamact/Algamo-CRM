import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from 'react-router';

import { api } from '@/lib/api';
import { SESSION_QUERY_KEY } from '@/lib/queryClient';
import { clearRuntimeCaches } from '@/lib/serviceWorker';

export interface SessionUser {
  id: string;
  email: string;
  display_name: string;
  /** Profil → Språk (#134): `sv`, `en`, or null for the organization's standard language. */
  locale: string | null;
  /** Inställningar → Utseende: a key of `UI_FONTS` (lib/uiFont.ts); `system` when absent. */
  ui_font?: string;
}

export interface Session {
  user: SessionUser;
  app_env: string;
  /** May create organizations (#28); no access to any organization's data by itself. */
  is_platform_admin?: boolean;
}

/** What the login page may offer (public, no user data). */
export interface AuthOptions {
  app_env: string;
  test_login: boolean;
  /** Sign in with Microsoft is configured (#7). */
  microsoft?: boolean;
  /** Sign in with Google is configured (#124). */
  google?: boolean;
}

/** Where "Logga in med Microsoft" starts the OAuth flow (a full page navigation). */
export function microsoftStartUrl(returnTo: string | null): string {
  return `/api/auth/microsoft/start?${new URLSearchParams({ return_to: safeReturnTo(returnTo) })}`;
}

/** Where "Logga in med Google" starts the OAuth flow (#124, a full page navigation). */
export function googleStartUrl(returnTo: string | null): string {
  return `/api/auth/google/start?${new URLSearchParams({ return_to: safeReturnTo(returnTo) })}`;
}

export { SESSION_QUERY_KEY };

/** The signed-in user. A 401 means nobody is signed in. */
export function useSession() {
  return useQuery({
    queryKey: SESSION_QUERY_KEY,
    queryFn: () => api<Session>('/auth/session'),
    staleTime: 5 * 60_000,
  });
}

export function useAuthOptions() {
  return useQuery({
    queryKey: ['auth', 'options'],
    queryFn: () => api<AuthOptions>('/auth/options'),
    staleTime: Infinity,
  });
}

export function login(email: string, password: string): Promise<void> {
  return api<void>('/auth/login', { method: 'POST', json: { email, password } });
}

/** Only exists outside production with ENABLE_TEST_LOGIN=true. */
export function testLogin(email: string): Promise<void> {
  return api<void>('/test/login', { method: 'POST', json: { email } });
}

/** Sign out, go to /login and forget every cached query (they belong to the old user). */
export function useLogout(): () => Promise<void> {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  return async () => {
    try {
      await api<void>('/auth/logout', { method: 'POST' });
    } finally {
      // Leave the signed-in pages first, so nothing refetches the session and redirects
      // with a return_to.
      await navigate('/login', { replace: true });
      queryClient.clear();
      // No cached data may outlive the session (#133).
      await clearRuntimeCaches();
    }
  };
}

/** `/login?return_to=<path>` for the page the user tried to open. */
export function loginPath(returnTo: string): string {
  if (!returnTo || returnTo === '/') return '/login';
  return `/login?return_to=${encodeURIComponent(returnTo)}`;
}

/**
 * Where to go after signing in. Only same-site paths are accepted, so a crafted link
 * cannot send the user to another site (`//evil.example`, `https://…`, `/\evil`, or
 * `/<tab>/evil.example`, which browsers read as `//evil.example`).
 */
export function safeReturnTo(value: string | null): string {
  if (!value || !value.startsWith('/') || value.startsWith('//')) return '/';
  for (const char of value) {
    if (char === '\\' || char.charCodeAt(0) < 0x20 || char.charCodeAt(0) === 0x7f) return '/';
  }
  if (value === '/login' || value.startsWith('/login?')) return '/';
  return value;
}
