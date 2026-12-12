import { type FormEvent, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { acceptDpa, type DpaStatus, useDpa, useSetDpa } from '@/api/dpa';
import { useToast } from '@/components/toast/Toast';
import { DPA } from '@/legal/documents';
import { LegalMarkdown } from '@/legal/LegalMarkdown';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { useOrg } from '@/org/useOrg';
import { usePermission } from '@/org/usePermission';
import { intlLocale } from '@/i18n/locale';

/**
 * "Personuppgiftsbiträdesavtal" (#114) under Inställningar → Integritet: the DPA from
 * docs/legal/, its state, and for org admins the acceptance with their stated role and an
 * explicit authority confirmation. Members read only. Älgamo's own organization
 * (`controller_self`) has nothing to accept.
 */
export function DpaSection() {
  const { t } = useTranslation();
  const ids = useId();
  const dpa = useDpa();
  return (
    <section className="settings-form" aria-labelledby={`${ids}-title`}>
      <h2 id={`${ids}-title`}>{t('privacy.dpa.title')}</h2>
      {dpa.isPending && <p>{t('common.loading')}</p>}
      {dpa.isError && <p role="alert">{t('errors.generic')}</p>}
      {dpa.data && <DpaBody status={dpa.data} />}
    </section>
  );
}

function DpaBody({ status }: { status: DpaStatus }) {
  const { t } = useTranslation();
  const canAccept = usePermission('org.settings.update');
  if (status.state === 'not_applicable') {
    return <p role="status">{t('privacy.dpa.notApplicable')}</p>;
  }
  return (
    <>
      <DpaStateLine status={status} />
      <div className="legal-document__scroll" tabIndex={0} aria-label={t('privacy.dpa.document')}>
        <LegalMarkdown body={DPA.body} />
      </div>
      {status.state !== 'accepted' &&
        (canAccept ? <AcceptForm /> : <p>{t('privacy.dpa.adminsAccept')}</p>)}
    </>
  );
}

function DpaStateLine({ status }: { status: DpaStatus }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const when = status.accepted_at
    ? new Intl.DateTimeFormat(intlLocale(), {
        dateStyle: 'medium',
        timeZone: organization.time_zone,
      }).format(new Date(status.accepted_at))
    : '';
  const accepted = {
    version: status.accepted_version ?? '',
    name: status.accepted_by_name ?? t('privacy.dpa.unknownUser'),
    title: status.signatory_title ?? '',
    date: when,
  };
  switch (status.state) {
    case 'accepted':
      return <p role="status">{t('privacy.dpa.accepted', accepted)}</p>;
    case 'new_version':
      return (
        <p role="status">
          <strong>{t('privacy.dpa.newVersion', { version: status.current_version })}</strong>{' '}
          {t('privacy.dpa.previouslyAccepted', accepted)}
        </p>
      );
    default:
      return (
        <p role="status">{t('privacy.dpa.notAccepted', { version: status.current_version })}</p>
      );
  }
}

function AcceptForm() {
  const { t } = useTranslation();
  const ids = useId();
  const { organization } = useOrg();
  const toast = useToast();
  const setDpa = useSetDpa();
  const [title, setTitle] = useState('');
  const [authority, setAuthority] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const { dpa } = await acceptDpa(organization.slug, {
        version: DPA.version,
        signatory_title: title.trim(),
        has_authority: true,
      });
      setDpa(dpa);
      toast({ message: t('privacy.dpa.saved') });
    } catch (caught) {
      setError(caught instanceof ApiError ? errorMessage(caught) : t('errors.generic'));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="settings-form" onSubmit={(event) => void submit(event)}>
      <div className="settings-form__field">
        <label htmlFor={`${ids}-title`}>{t('privacy.dpa.signatoryTitle')}</label>
        <input
          id={`${ids}-title`}
          value={title}
          maxLength={200}
          required
          onChange={(event) => setTitle(event.target.value)}
        />
        <span className="settings-form__hint">{t('privacy.dpa.signatoryTitleHint')}</span>
      </div>
      <label className="dpa-authority">
        <input
          type="checkbox"
          checked={authority}
          onChange={(event) => setAuthority(event.target.checked)}
        />
        {t('privacy.dpa.authority')}
      </label>
      {error && <p role="alert">{error}</p>}
      <div>
        <button
          type="submit"
          className="button button--primary"
          disabled={busy || !authority || !title.trim()}
        >
          {t('privacy.dpa.accept')}
        </button>
      </div>
    </form>
  );
}
