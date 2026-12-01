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
