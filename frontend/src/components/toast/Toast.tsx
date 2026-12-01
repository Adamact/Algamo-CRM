import {
  createContext,
  type ReactNode,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { useTranslation } from 'react-i18next';

import { onRateLimited } from '@/lib/api';

import './Toast.css';

export interface ToastOptions {
  message: string;
  action?: { label: string; onClick: () => void | Promise<void> };
  /** Milliseconds before it disappears; default 5 s. */
  duration?: number;
}

interface ToastItem extends ToastOptions {
  id: number;
}

/** At most one rate-limit toast in this many milliseconds. */
const RATE_LIMIT_TOAST_GAP_MS = 4000;

const ToastContext = createContext<((options: ToastOptions) => void) | null>(null);

/** Show a toast: `const toast = useToast(); toast({ message, action })`. */
export function useToast(): (options: ToastOptions) => void {
  const show = useContext(ToastContext);
  if (!show) throw new Error('useToast() needs a ToastProvider');
  return show;
}

function ToastView({ toast, onClose }: { toast: ToastItem; onClose: (id: number) => void }) {
  const { t } = useTranslation();
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  useEffect(() => {
    timer.current = setTimeout(() => onClose(toast.id), toast.duration ?? 5000);
    return () => clearTimeout(timer.current);
  }, [toast, onClose]);

  return (
    <div className="toast" role="status">
      <span className="toast__message">{toast.message}</span>
      {toast.action && (
        <button
          type="button"
          className="toast__action"
          onClick={() => {
            onClose(toast.id);
            void toast.action?.onClick();
          }}
        >
          {toast.action.label}
        </button>
      )}
      <button
        type="button"
        className="toast__close"
        aria-label={t('toast.close')}
        onClick={() => onClose(toast.id)}
      >
        ×
      </button>
    </div>
  );
}

/** Toasts in the bottom corner; announced politely to screen readers. */
export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const nextId = useRef(1);

  const close = useCallback((id: number) => {
    setToasts((current) => current.filter((toast) => toast.id !== id));
  }, []);
  const show = useCallback((options: ToastOptions) => {
    const id = nextId.current++;
    setToasts((current) => [...current.slice(-2), { ...options, id }]);
  }, []);
  const value = useMemo(() => show, [show]);
  const { t } = useTranslation();
  const lastRateLimitToast = useRef(0);

  // A 429 from any request (#109): one toast, not one per refused request.
  useEffect(
    () =>
      onRateLimited(() => {
        const now = Date.now();
        if (now - lastRateLimitToast.current < RATE_LIMIT_TOAST_GAP_MS) return;
        lastRateLimitToast.current = now;
        show({ message: t('errors.rateLimitedToast') });
      }),
    [show, t],
  );

  return (
    <ToastContext.Provider value={value}>
      {children}
      <div className="toasts" aria-live="polite">
        {toasts.map((toast) => (
          <ToastView key={toast.id} toast={toast} onClose={close} />
        ))}
      </div>
    </ToastContext.Provider>
  );
}
