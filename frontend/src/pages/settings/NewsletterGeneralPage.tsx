import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { useNewsletterGeneral, useSaveNewsletterGeneral } from '@/api/newsletter';
import { PageHeader } from '@/components/shell/PageHeader';
import { useToast } from '@/components/toast/Toast';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';

import './settings.css';

/**
 * Inställningar → Nyhetsbrev → Allmänt (#139), admins only: whether signups keep the IP
 * address and user agent as proof of consent (purged 24 months after the consent ends).
 */
export function NewsletterGeneralPage() {
  const { t } = useTranslation();
  const settings = useNewsletterGeneral();
  const save = useSaveNewsletterGeneral();
  const toast = useToast();
  const ids = useId();
  const [busy, setBusy] = useState(false);

  async function toggle(store: boolean) {
    setBusy(true);
    try {
      await save({ store_consent_ip: store });
      toast({ message: t('newsletter.general.saved') });
    } catch (caught) {
      toast({ message: caught instanceof ApiError ? errorMessage(caught) : t('errors.generic') });
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageHeader title={t('newsletter.general.title')} />
      {settings.isPending && <p>{t('common.loading')}</p>}
      {settings.isError && <p role="alert">{t('errors.generic')}</p>}
      {settings.data && (
        <div className="settings-form">
          <div className="settings-form__field">
            <label>
              <input
                type="checkbox"
                checked={settings.data.store_consent_ip}
                disabled={busy}
                aria-describedby={`${ids}-help`}
                onChange={(event) => void toggle(event.target.checked)}
              />{' '}
              {t('newsletter.general.storeIp')}
            </label>
            <p id={`${ids}-help`} className="settings-form__hint">
              {t('newsletter.general.storeIpHelp')}
            </p>
          </div>
        </div>
      )}
    </>
  );
}
