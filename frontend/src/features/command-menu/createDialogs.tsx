import { useSyncExternalStore } from 'react';

import { CompanyDialog } from '@/features/companies/CompanyDialog';
import { DealDialog } from '@/features/deals/DealDialog';
import { PersonDialog } from '@/features/people/PersonDialog';

/** Nytt företag, Ny kontaktperson and Ny affär from ⌘K (#51): the same dialogs as the lists. */
export type CreateKind = 'company' | 'person' | 'deal';

let open: CreateKind | null = null;
const listeners = new Set<() => void>();

function set(next: CreateKind | null) {
  open = next;
  for (const listener of listeners) listener();
}

export function openCreateDialog(kind: CreateKind): void {
  set(kind);
}

export function closeCreateDialog(): void {
  set(null);
}

function useOpenDialog(): CreateKind | null {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => open,
    () => open,
  );
}

/** Mounted once in the app shell. */
export function CreateDialogHost() {
  const kind = useOpenDialog();
  const close = closeCreateDialog;
  if (kind === 'company') return <CompanyDialog onClose={close} />;
  if (kind === 'person') return <PersonDialog onClose={close} />;
  if (kind === 'deal') return <DealDialog onClose={close} />;
  return null;
}
