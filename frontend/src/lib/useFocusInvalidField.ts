import { useEffect, useRef } from 'react';

/**
 * After a refused save, move focus to the first field marked `aria-invalid`.
 *
 * The record forms are longer than the dialog they sit in: the save button is at the
 * bottom and the refused field is often above the fold, so its message appeared out of
 * sight and the form looked as if nothing had happened. Focus scrolls the field into
 * view and a screen reader reads its message (`aria-describedby`).
 *
 * `error` is the save's error: each refusal is a new object, so the same mistake twice
 * moves focus twice. Put the returned ref on the form.
 */
export function useFocusInvalidField<T extends HTMLElement = HTMLFormElement>(error: unknown) {
  const ref = useRef<T>(null);
  useEffect(() => {
    if (!error) return;
    ref.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus();
  }, [error]);
  return ref;
}
