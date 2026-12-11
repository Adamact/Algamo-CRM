import { ApiError } from '@/lib/api';
import { orgPath } from '@/org/useOrg';

export type ExportFormat = 'xlsx' | 'csv_excel' | 'csv_utf8';

/** What "Exportera" sends (#64): the view as the user sees it, unsaved changes included. */
export interface ViewExportRequest {
  entity_type: string;
  format: ExportFormat;
  search: string | null;
  filters: unknown[];
  sort: string | null;
  columns: { name: string; header: string }[];
  /** Per select column: value → the label the table shows. */
  options: Record<string, Record<string, string>>;
  /** "Endast markerade rader"; null exports the whole view. */
  ids: string[] | null;
  title: string;
  view_name: string | null;
  labels: { yes: string; no: string; currency: string; deleted: string };
}

export interface DownloadedFile {
  blob: Blob;
  filename: string;
}

/** POST, and the attachment it answers with (never stored or e-mailed: R1). */
async function download(path: string, body: unknown, fallback: string): Promise<DownloadedFile> {
  const response = await fetch(`/api${path}`, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', 'X-CRM-Request': '1' },
    body: JSON.stringify(body ?? {}),
  });
  if (!response.ok) {
    let code = 'http_error';
    let details: Record<string, unknown> = {};
    try {
      const json = (await response.json()) as {
        error?: { code?: string; details?: Record<string, unknown> };
      };
      code = json.error?.code ?? code;
      details = json.error?.details ?? {};
    } catch {
      // Not JSON.
    }
    throw new ApiError(response.status, code, response.headers.get('X-Request-ID'), details);
  }
  const disposition = response.headers.get('Content-Disposition') ?? '';
  const filename = /filename="([^"]+)"/.exec(disposition)?.[1] ?? fallback;
  return { blob: await response.blob(), filename };
}

export function exportView(slug: string, body: ViewExportRequest): Promise<DownloadedFile> {
  const extension = body.format === 'xlsx' ? 'xlsx' : 'csv';
  return download(orgPath(slug, '/export/view'), body, `export.${extension}`);
}

/** "Exportera all data": the organization's backup zip, streamed. */
export function exportBackup(slug: string): Promise<DownloadedFile> {
  return download(orgPath(slug, '/export/backup'), {}, `${slug}_backup.zip`);
}
