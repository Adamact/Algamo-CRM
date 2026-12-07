/**
 * Which compose dialog is open (#75). Any feature opens it with `openComposeDialog`; the
 * app shell's `ComposeDialogHost` shows it. One dialog at a time: outreach is one contact
 * at a time (R9).
 */
export interface ComposeOptions {
  /** The contact to write to. Without it the dialog first asks for one. */
  contactId?: string;
  /** Ask for one of this company's contacts (the Företag page). */
  companyId?: string;
  /** Preselects **Koppla till affär**. */
  dealId?: string;
  /** A template instead of the default (follow-ups, #92). */
  templateId?: string;
}

export interface ComposeRequest extends ComposeOptions {
  key: number;
}

let request: ComposeRequest | null = null;
let counter = 0;
const listeners = new Set<() => void>();

function set(next: ComposeRequest | null) {
  request = next;
  for (const listener of listeners) listener();
}

export function openComposeDialog(options: ComposeOptions = {}): void {
  counter += 1;
  set({ ...options, key: counter });
}

export function closeComposeDialog(): void {
  set(null);
}

export function getRequest(): ComposeRequest | null {
  return request;
}

export function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}
