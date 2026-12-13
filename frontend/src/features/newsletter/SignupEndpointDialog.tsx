import { type FormEvent, useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import {
  createSignupEndpoint,
  type SignupEndpoint,
  type SignupEndpointWithSecret,
  updateSignupEndpoint,
  useRefreshSignupEndpoints,
} from '@/api/newsletterSignup';
import { useToast } from '@/components/toast/Toast';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { useOrg } from '@/org/useOrg';

import '@/components/records/records.css';

interface SignupEndpointDialogProps {
  /** Editing this endpoint; a new one when left out. */
  endpoint?: SignupEndpoint;
  onClose: () => void;
  /** A new endpoint and its secret, to show once. */
  onCreated: (result: SignupEndpointWithSecret) => void;
}

/** A redirect the API accepts: an https URL with a host and no spaces. */
export function isHttpsUrl(value: string): boolean {
  if (/\s/.test(value)) return false;
  try {
    const url = new URL(value);
    return url.protocol === 'https:' && url.hostname !== '';
  } catch {
    return false;
  }
}

/**
 * "Nytt anmälningsformulär" / "Ändra anmälningsformulär" (#147). The consent text is
 * what the website's checkbox says; changing it gives a new version, and earlier
 * consents keep the text they were given with. New endpoints start from the default text
 * of #143 (in the catalog), which the admin edits.
 */
export function SignupEndpointDialog({ endpoint, onClose, onCreated }: SignupEndpointDialogProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const refresh = useRefreshSignupEndpoints();
  const ids = useId();
  const nameRef = useRef<HTMLInputElement>(null);
  const [name, setName] = useState(endpoint?.name ?? '');
  const [text, setText] = useState(
    endpoint?.consent_text ?? t('newsletterSignup.defaultConsentText'),
  );
  const [template, setTemplate] = useState(endpoint?.doi_template_ref ?? '');
  const [redirect, setRedirect] = useState(endpoint?.redirect_url ?? '');
  const [active, setActive] = useState(endpoint?.is_active ?? true);
  const [busy, setBusy] = useState(false);
  const [redirectError, setRedirectError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const textChanged = endpoint !== undefined && text.trim() !== endpoint.consent_text;

  const close = useRef(onClose);
  useEffect(() => {
    close.current = onClose;
  }, [onClose]);
  useEffect(() => {
    nameRef.current?.focus();
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') close.current();
    }
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    if (!isHttpsUrl(redirect.trim())) {
      setRedirectError(t('newsletterSignup.form.httpsOnly'));
      return;
    }
    setRedirectError(null);
    const input = {
      name: name.trim(),
      consent_text: text.trim(),
      doi_template_ref: template.trim(),
      redirect_url: redirect.trim(),
      is_active: active,
    };
    setBusy(true);
    try {
      if (endpoint) {
        const { endpoint: saved } = await updateSignupEndpoint(
          organization.slug,
          endpoint.id,
          input,
        );
        toast({
          message:
            saved.consent_text_version !== endpoint.consent_text_version
              ? t('newsletterSignup.savedVersion', { version: saved.consent_text_version })
              : t('newsletterSignup.saved'),
        });
        await refresh();
        onClose();
      } else {
        const result = await createSignupEndpoint(organization.slug, input);
        await refresh();
        onCreated(result);
      }
    } catch (caught) {
      const message = caught instanceof ApiError ? errorMessage(caught) : t('errors.generic');
      if (caught instanceof ApiError && caught.details?.field === 'redirect_url') {
        setRedirectError(message);
      } else {
        setError(message);
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="dialog-backdrop">
      <form
        className="dialog signup-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby={`${ids}-title`}
        noValidate
        onSubmit={(event) => void submit(event)}
      >
        <h2 id={`${ids}-title`}>
          {endpoint ? t('newsletterSignup.edit') : t('newsletterSignup.new')}
        </h2>
        <fieldset className="settings-form" disabled={busy}>
          <div className="settings-form__field">
            <label htmlFor={`${ids}-name`}>{t('newsletterSignup.form.name')}</label>
            <input
              ref={nameRef}
              id={`${ids}-name`}
              type="text"
              required
              maxLength={100}
              placeholder={t('newsletterSignup.form.namePlaceholder')}
              value={name}
              onChange={(event) => setName(event.target.value)}
            />
          </div>
          <div className="settings-form__field">
            <label htmlFor={`${ids}-text`}>{t('newsletterSignup.form.consentText')}</label>
            <textarea
              id={`${ids}-text`}
              required
              rows={5}
              maxLength={2000}
              value={text}
              aria-describedby={`${ids}-text-help`}
              onChange={(event) => setText(event.target.value)}
            />
            <p id={`${ids}-text-help`} className="settings-form__hint">
              {endpoint
                ? t('newsletterSignup.form.consentVersion', {
                    version: endpoint.consent_text_version,
                  })
                : t('newsletterSignup.form.consentHelp')}
            </p>
            {textChanged && (
              <p className="settings-form__warning" role="status">
                {t('newsletterSignup.form.versionNote')}
              </p>
            )}
          </div>
          <div className="settings-form__field">
            <label htmlFor={`${ids}-template`}>{t('newsletterSignup.form.template')}</label>
            <input
              id={`${ids}-template`}
              type="text"
              inputMode="numeric"
              required
              maxLength={64}
              value={template}
              aria-describedby={`${ids}-template-help`}
              onChange={(event) => setTemplate(event.target.value)}
            />
            <p id={`${ids}-template-help`} className="settings-form__hint">
              {t('newsletterSignup.form.templateHelp')}
            </p>
          </div>
          <div className="settings-form__field">
            <label htmlFor={`${ids}-redirect`}>{t('newsletterSignup.form.redirect')}</label>
            <input
              id={`${ids}-redirect`}
              type="url"
              required
              maxLength={500}
              placeholder={t('newsletterSignup.form.redirectPlaceholder')}
              value={redirect}
              aria-invalid={redirectError ? true : undefined}
              aria-describedby={`${ids}-redirect-help`}
              onChange={(event) => {
                setRedirect(event.target.value);
                setRedirectError(null);
              }}
            />
            <p
              id={`${ids}-redirect-help`}
              className={redirectError ? 'settings-form__warning' : 'settings-form__hint'}
              role={redirectError ? 'alert' : undefined}
            >
              {redirectError ?? t('newsletterSignup.form.redirectHelp')}
            </p>
          </div>
          <label>
            <input
              type="checkbox"
              checked={active}
              onChange={(event) => setActive(event.target.checked)}
            />{' '}
            {t('newsletterSignup.form.active')}
          </label>
          {error && (
            <p className="settings-form__warning" role="alert">
              {error}
            </p>
          )}
        </fieldset>
        <div className="dialog__actions">
          <button type="button" className="button" onClick={onClose}>
            {t('newsletterSignup.cancel')}
          </button>
          <button type="submit" className="button button--primary" disabled={busy}>
            {endpoint ? t('newsletterSignup.form.save') : t('newsletterSignup.form.create')}
          </button>
        </div>
      </form>
    </div>
  );
}
