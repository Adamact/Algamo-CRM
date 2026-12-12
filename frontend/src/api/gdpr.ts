import { api, ApiError } from '@/lib/api';
import { orgPath } from '@/org/useOrg';

/** Who a register-extract request (#115) can be about, found by e-mail address. */
export interface GdprSubjects {
  email: string;
  contacts: { id: string; name: string | null; deleted_at: string | null }[];
  users: { id: string; name: string; status: string }[];
  unlinked_messages: number;
}

export type GdprSubject = { contact_id: string } | { user_id: string } | { email: string };

export function findGdprSubjects(slug: string, email: string): Promise<GdprSubjects> {
  return api(orgPath(slug, `/gdpr/subjects?email=${encodeURIComponent(email)}`));
}

/** The register extract as a zip, for the browser to save (never e-mailed: R1). */
export async function exportPersonalData(
  slug: string,
  subject: GdprSubject,
): Promise<{ blob: Blob; filename: string }> {
  const response = await fetch(`/api${orgPath(slug, '/gdpr/export')}`, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', 'X-CRM-Request': '1' },
    body: JSON.stringify(subject),
  });
  if (!response.ok) {
    let code = 'http_error';
    try {
      const body = (await response.json()) as { error?: { code?: string } };
      code = body.error?.code ?? code;
    } catch {
      // Not JSON.
    }
    throw new ApiError(response.status, code, response.headers.get('X-Request-ID'));
  }
  const disposition = response.headers.get('Content-Disposition') ?? '';
  const filename = /filename="([^"]+)"/.exec(disposition)?.[1] ?? 'registerutdrag.zip';
  return { blob: await response.blob(), filename };
}

/** Save a downloaded file in the browser. */
export function saveFile(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

/** Permanent erasure (#116): org admins only. */
export type ErasureReason = 'subject_request' | 'objection' | 'retention' | 'other';

export interface ErasureCounts {
  contacts: number;
  email_addresses: number;
  notes: number;
  notes_to_review: number;
  tasks: number;
  tasks_kept: number;
  files: number;
  email_messages: number;
  email_messages_shared: number;
  email_drafts: number;
  follow_ups: number;
  deals_unlinked: number;
  /** Quotes kept without their contact person. */
  quotes_unlinked: number;
  tags: number;
  favorites: number;
  /** Newsletter consents (#138). */
  newsletter_consents: number;
  history_events: number;
}

/** Notes kept because other records share them: the admin reviews them by hand. */
export interface NoteToReview {
  id: string;
  title: string | null;
}

export interface ErasurePreview {
  counts: ErasureCounts;
  notes_to_review: NoteToReview[];
}

export interface ErasureResult extends ErasurePreview {
  erasure_id: string;
}

/** What "Radera permanent" would remove. Changes nothing. */
export function previewErasure(slug: string, contactId: string): Promise<ErasurePreview> {
  return api(orgPath(slug, '/gdpr/erasure-preview'), {
    method: 'POST',
    json: { contact_id: contactId },
  });
}

export function eraseContact(
  slug: string,
  body: { contact_id: string; reason: ErasureReason; note: string | null; confirmation: string },
): Promise<ErasureResult> {
  return api(orgPath(slug, '/gdpr/erasures'), { method: 'POST', json: body });
}
