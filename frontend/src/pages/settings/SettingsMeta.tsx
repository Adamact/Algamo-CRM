import { type ReactNode, useState } from 'react';
import { useTranslation } from 'react-i18next';

import i18n from '@/i18n';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { useOrg } from '@/org/useOrg';
import { intlLocale } from '@/i18n/locale';

/** A settings save that failed: the 409 of a stale form gets its own message (#86). */
export function settingsErrorMessage(caught: unknown): string {
  if (caught instanceof ApiError) {
    return caught.code === 'stale_write' ? i18n.t('settings.conflict') : errorMessage(caught);
  }
  return i18n.t('errors.generic');
}

/**
 * "Senast ändrad av …" and the Ändringshistorik of a settings row. The history exists
 * once the organization has saved (`id` is null while the defaults apply).
 */
export function SettingsMeta({
  settings,
  renderHistory,
}: {
  settings: { id: string | null; updated_at: string | null; updated_by: { name: string } | null };
  renderHistory: (id: string) => ReactNode;
}) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const [showHistory, setShowHistory] = useState(false);

  const updated =
    settings.updated_by && settings.updated_at
      ? t('settings.lastChanged', {
          name: settings.updated_by.name,
          date: new Intl.DateTimeFormat(intlLocale(), {
            dateStyle: 'medium',
            timeStyle: 'short',
            timeZone: organization.time_zone,
          }).format(new Date(settings.updated_at)),
        })
      : null;

  return (
    <div className="settings-form__meta">
      {updated && <p>{updated}</p>}
      {settings.id && (
        <>
          <h2 className="work-settings__history-title">{t('settings.history')}</h2>
          <button type="button" className="button" onClick={() => setShowHistory((v) => !v)}>
            {showHistory ? t('settings.hideHistory') : t('settings.showHistory')}
          </button>
          {showHistory && renderHistory(settings.id)}
        </>
      )}
    </div>
  );
}
