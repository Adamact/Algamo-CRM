import { useEffect, useId, useRef } from 'react';
import { useTranslation } from 'react-i18next';

import { useToast } from '@/components/toast/Toast';
import { repositoryFileUrl } from '@/lib/repository';

import '@/components/records/records.css';

const DOCS = repositoryFileUrl('docs/integrations/newsletter-signup.md');

interface SecretOnceDialogProps {
  name: string;
  secret: string;
  /** After "Skapa ny hemlighet": until when the previous secret still works (formatted). */
  previousValidUntil?: string | null;
  /** Closing forgets the secret: the parent drops it from its state. */
  onClose: () => void;
}

/**
 * A signup endpoint's secret (#147), shown once after a create or "Skapa ny hemlighet".
 * It lives only in the parent's state, never in the query cache, and is gone when the
 * dialog closes.
 */
export function SecretOnceDialog({
  name,
  secret,
  previousValidUntil,
  onClose,
}: SecretOnceDialogProps) {
  const { t } = useTranslation();
  const toast = useToast();
  const ids = useId();
  const done = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    done.current?.focus();
  }, []);

  async function copy() {
    await navigator.clipboard.writeText(secret);
    toast({ message: t('newsletterSignup.secret.copied') });
  }

  return (
    <div className="dialog-backdrop">
      <div
        className="dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby={`${ids}-title`}
        aria-describedby={`${ids}-once`}
      >
        <h2 id={`${ids}-title`}>{t('newsletterSignup.secret.title', { name })}</h2>
        <p id={`${ids}-once`} className="settings-form__warning">
          {t('newsletterSignup.secret.once')}
        </p>
        <code className="signup-secret" aria-label={t('newsletterSignup.secret.label')}>
          {secret}
        </code>
        {previousValidUntil && (
          <p className="settings-form__hint">
            {t('newsletterSignup.secret.previousValid', { time: previousValidUntil })}
          </p>
        )}
        <p>
          <a href={DOCS} target="_blank" rel="noopener noreferrer">
            {t('newsletterSignup.secret.docs')}
          </a>
        </p>
        <div className="dialog__actions">
          <button type="button" className="button" onClick={() => void copy()}>
            {t('newsletterSignup.secret.copy')}
          </button>
          <button ref={done} type="button" className="button button--primary" onClick={onClose}>
            {t('newsletterSignup.secret.done')}
          </button>
        </div>
      </div>
    </div>
  );
}
