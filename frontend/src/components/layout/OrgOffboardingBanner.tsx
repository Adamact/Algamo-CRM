import { useTranslation } from 'react-i18next';

import { offboardingDate } from '@/lib/errors';
import { useOrg } from '@/org/useOrg';

import '@/features/mail/mail-banner.css';

/**
 * "Organisationen avslutas 8 januari 2027 och är skrivskyddad." (#118): shown while the
 * organization is being offboarded. The API refuses every change until it is deleted.
 */
export function OrgOffboardingBanner() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const at = organization.offboarding_scheduled_at;
  if (!at) return null;
  return (
    <div className="mail-banner" role="status">
      <p>{t('tenancy.offboarding', { date: offboardingDate(at) })}</p>
    </div>
  );
}
