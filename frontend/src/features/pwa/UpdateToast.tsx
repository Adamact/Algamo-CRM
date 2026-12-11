import { useUpdateToast } from '@/features/pwa/useUpdateToast';

/** Renders nothing; shows the update toast inside the app's ToastProvider (#133). */
export function UpdateToast() {
  useUpdateToast();
  return null;
}
