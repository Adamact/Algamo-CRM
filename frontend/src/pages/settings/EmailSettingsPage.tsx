import { useTranslation } from 'react-i18next';

import { MAIL_SETTINGS_SECTIONS } from '@/features/mail/settings/sections';
import { PageHeader } from '@/components/shell/PageHeader';

import '@/features/mail/settings/mail-settings.css';

/** Inställningar → E-post (#69): the sections from features/mail/settings/sections.ts. */
export function EmailSettingsPage() {
  const { t } = useTranslation();
  return (
    <>
      <PageHeader title={t('mail.connect.pageTitle')} />
      <div className="mail-settings">
        {MAIL_SETTINGS_SECTIONS.map(({ id, component: Section }) => (
          <Section key={id} />
        ))}
      </div>
    </>
  );
}
