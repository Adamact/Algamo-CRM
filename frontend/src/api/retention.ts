import type { NoteToReview } from '@/api/gdpr';
import type { DataSource, LegalBasis } from '@/api/privacy';
import { api } from '@/lib/api';
import { orgPath } from '@/org/useOrg';

/** A contact the nightly scan flagged for retention review ("Gallring", #117). */
export interface FlaggedContact {
  id: string;
  name: string | null;
  company_id: string | null;
  company_name: string | null;
  last_activity_at: string;
  flagged_at: string;
  data_source: DataSource;
  legal_basis: LegalBasis;
}

export interface RetentionReview {
  contacts: FlaggedContact[];
  count: number;
  /** "Behåll" and the bulk erasure take at most this many contacts at once. */
  bulk_limit: number;
}

export const retentionKey = (slug: string) => ['org', slug, 'privacy', 'retention'] as const;
export const retentionCountKey = (slug: string) =>
  ['org', slug, 'privacy', 'retention', 'count'] as const;

export function fetchRetentionReview(slug: string): Promise<RetentionReview> {
  return api(orgPath(slug, '/privacy/retention'));
}

/** The badge "{n} kontakter att granska för gallring" on Inställningar → Integritet. */
export function fetchRetentionCount(slug: string): Promise<{ count: number }> {
  return api(orgPath(slug, '/privacy/retention/count'));
}

/** "Behåll": keep the contacts until a date, with a reason; clears the flag. */
export function keepContacts(
  slug: string,
  body: { contact_ids: string[]; keep_until: string; reason: string },
): Promise<{ kept: number; count: number }> {
  return api(orgPath(slug, '/privacy/retention/keep'), { method: 'POST', json: body });
}

/** "Radera permanent (GDPR)" for several flagged contacts: one confirmation, one request. */
export function eraseFlaggedContacts(
  slug: string,
  body: { contact_ids: string[]; confirmation: string },
): Promise<{ erased: number; notes_to_review: NoteToReview[]; count: number }> {
  return api(orgPath(slug, '/privacy/retention/erase'), { method: 'POST', json: body });
}
