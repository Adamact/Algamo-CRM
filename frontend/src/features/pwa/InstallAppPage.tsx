import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { PageHeader } from '@/components/shell/PageHeader';
import { type InstallMethod, installMethod, promptInstall } from '@/lib/serviceWorker';

import './pwa.css';

/** Inställningar → Installera appen (#133): home-screen install, per browser. */
export function InstallAppPage() {
  const { t } = useTranslation();
  const [method, setMethod] = useState<InstallMethod>(() => installMethod());

  // Chromium may offer its prompt after the page has rendered.
  useEffect(() => {
    const refresh = () => setMethod(installMethod());
    window.addEventListener('beforeinstallprompt', refresh);
    window.addEventListener('appinstalled', refresh);
    return () => {
      window.removeEventListener('beforeinstallprompt', refresh);
      window.removeEventListener('appinstalled', refresh);
    };
  }, []);

  async function install() {
    await promptInstall();
    setMethod(installMethod());
  }

  return (
    <>
      <PageHeader title={t('pwa.install.title')} />
      <section className="install-app">
        <p>{t('pwa.install.intro')}</p>
        {method === 'installed' && <p role="status">{t('pwa.install.installed')}</p>}
        {method === 'prompt' && (
          <button type="button" className="button button--primary" onClick={() => void install()}>
            {t('pwa.install.button')}
          </button>
        )}
        {method === 'ios' && <p>{t('pwa.install.ios')}</p>}
        {method === 'browser' && <p>{t('pwa.install.browser')}</p>}
        <p className="install-app__privacy">{t('pwa.install.privacy')}</p>
      </section>
    </>
  );
}
