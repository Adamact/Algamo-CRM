import { type FormEvent, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import {
  exportPersonalData,
  findGdprSubjects,
  type GdprSubject,
  type GdprSubjects,
  saveFile,
} from '@/api/gdpr';
import { ErasureDialog } from '@/components/privacy/ErasureDialog';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { useOrg } from '@/org/useOrg';
import { usePermission } from '@/org/usePermission';

/**
 * "Begäran om registerutdrag" (#115) under Inställningar → Integritet: find everything
 * the organization holds about one e-mail address and download it as a zip. The CRM never
 * sends it (R1); the admin checks it and sends it from their own mail client.
 */
export function GdprRequestsSection() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const ids = useId();
  const [email, setEmail] = useState('');
  const [found, setFound] = useState<GdprSubjects | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // "Begäran om radering" (#116): org admins erase a found contact permanently.
  const canErase = usePermission('gdpr.erase');
  const [erasing, setErasing] = useState<{ id: string; name: string | null } | null>(null);

  async function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      setFound(await findGdprSubjects(organization.slug, email.trim()));
    } catch (caught) {
      setError(caught instanceof ApiError ? errorMessage(caught) : t('errors.generic'));
    } finally {
      setBusy(false);
    }
  }

  async function download(subject: GdprSubject) {
    setBusy(true);
    setError(null);
    try {
      const { blob, filename } = await exportPersonalData(organization.slug, subject);
      saveFile(blob, filename);
    } catch (caught) {
      setError(caught instanceof ApiError ? errorMessage(caught) : t('errors.generic'));
    } finally {
      setBusy(false);
    }
  }

  const nothing =
    found !== null &&
    found.contacts.length === 0 &&
    found.users.length === 0 &&
    found.unlinked_messages === 0;

  return (
    <section className="settings-form" aria-labelledby={`${ids}-title`}>
      <h2 id={`${ids}-title`}>{t('gdpr.title')}</h2>
      <p className="settings-form__hint">{t('gdpr.intro')}</p>
      {canErase && <p className="settings-form__hint">{t('gdpr.erasureIntro')}</p>}
      <form className="settings-form__field" onSubmit={(event) => void search(event)}>
        <label htmlFor={`${ids}-email`}>{t('gdpr.email')}</label>
        <input
          id={`${ids}-email`}
          type="email"
          value={email}
          onChange={(event) => setEmail(event.target.value)}
        />
        <span>
          <button type="submit" className="button" disabled={busy || email.trim().length < 3}>
            {t('gdpr.search')}
          </button>
        </span>
      </form>
      {found && (
        <div className="settings-form__field" role="status">
          <p className="settings-form__hint">{t('gdpr.warning')}</p>
          {nothing && <p>{t('gdpr.nothing')}</p>}
          <ul>
            {found.contacts.map((contact) => (
              <li key={contact.id}>
                {t('gdpr.contact', { name: contact.name ?? found.email })}{' '}
                <button
                  type="button"
                  className="button button--small"
                  disabled={busy}
                  onClick={() => void download({ contact_id: contact.id })}
                >
                  {t('gdpr.export')}
                </button>{' '}
                {canErase && (
                  <button
                    type="button"
                    className="button button--small"
                    disabled={busy}
                    onClick={() => setErasing({ id: contact.id, name: contact.name })}
                  >
                    {t('gdpr.erasure.action')}
                  </button>
                )}
              </li>
            ))}
            {found.users.map((user) => (
              <li key={user.id}>
                {t('gdpr.member', { name: user.name })}{' '}
                <button
                  type="button"
                  className="button button--small"
                  disabled={busy}
                  onClick={() => void download({ user_id: user.id })}
                >
                  {t('gdpr.export')}
                </button>
              </li>
            ))}
            {found.unlinked_messages > 0 && (
              <li>
                {t('gdpr.unlinked', { count: found.unlinked_messages })}{' '}
                <button
                  type="button"
                  className="button button--small"
                  disabled={busy}
                  onClick={() => void download({ email: found.email })}
                >
                  {t('gdpr.export')}
                </button>
              </li>
            )}
          </ul>
        </div>
      )}
      {error && (
        <p className="settings-form__hint" role="alert">
          {error}
        </p>
      )}
      {erasing && (
        <ErasureDialog
          contactId={erasing.id}
          contactName={erasing.name}
          onClose={() => setErasing(null)}
          onErased={() =>
            setFound(
              (current) =>
                current && {
                  ...current,
                  contacts: current.contacts.filter((contact) => contact.id !== erasing.id),
                },
            )
          }
        />
      )}
    </section>
  );
}
