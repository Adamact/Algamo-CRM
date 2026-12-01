import { api } from '@/lib/api';
import { orgPath } from '@/org/useOrg';

/** Kom igång (#29). */
export interface OnboardingStep {
  id: string;
  label_key: string;
  /** App path inside the organization. */
  href: string;
  done: boolean;
}

export interface Onboarding {
  dismissed: boolean;
  steps: OnboardingStep[];
  done: number;
  total: number;
}

export function fetchOnboarding(slug: string): Promise<Onboarding> {
  return api(orgPath(slug, '/onboarding'));
}

export function dismissOnboarding(slug: string): Promise<Onboarding> {
  return api(orgPath(slug, '/onboarding/dismiss'), { method: 'POST' });
}

export function restoreOnboarding(slug: string): Promise<Onboarding> {
  return api(orgPath(slug, '/onboarding/restore'), { method: 'POST' });
}

export const onboardingKey = (slug: string) => ['org', slug, 'onboarding'] as const;
