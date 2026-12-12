import { useTranslation } from 'react-i18next';

import { SUPPORT_LEVEL_KEYS } from '@/api/supportAccess';
import { useOrg } from '@/org/useOrg';
import { intlLocale } from '@/i18n/locale';

import '@/pages/settings/support-access.css';

/**
 * "Supportåtkomst – går ut 14:30" (#33): always shown while the platform admin works in an
 * organization through a support grant, so it is never mistaken for a membership.
 */
export function SupportBanner() {
  const { t } = useTranslation();
  const { organization, support } = useOrg();
  if (!support) return null;
  const time = new Intl.DateTimeFormat(intlLocale(), {
    dateStyle: 'short',
    timeStyle: 'short',
    timeZone: organization.time_zone,
  }).format(new Date(support.expires_at));
  return (
    <div className="support-banner" role="status">
      {t('support.banner', { time, level: t(SUPPORT_LEVEL_KEYS[support.level]) })}
    </div>
  );
}
