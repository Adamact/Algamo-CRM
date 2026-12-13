import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import {
  type NotificationPreference,
  type NotificationType,
  useNotificationPreferences,
  useSaveNotificationPreference,
} from '@/api/notifications';
import { PageHeader } from '@/components/shell/PageHeader';
import { RouteSkeleton } from '@/components/states/RouteSkeleton';
import { usePermission } from '@/org/usePermission';

import '@/features/notifications/notifications.css';

const LABEL_KEYS = {
  task_assigned: 'fields.notification_preference.type.task_assigned',
  task_due: 'fields.notification_preference.type.task_due',
  reply_received: 'fields.notification_preference.type.reply_received',
  follow_ups_reassigned: 'fields.notification_preference.type.follow_ups_reassigned',
  final_review_due: 'fields.notification_preference.type.final_review_due',
  daily_summary: 'fields.notification_preference.type.daily_summary',
  webhook_disabled: 'fields.notification_preference.type.webhook_disabled',
  newsletter_complaint: 'fields.notification_preference.type.newsletter_complaint',
} as const satisfies Record<NotificationType, string>;

const DESCRIPTION_KEYS = {
  task_assigned: 'notifications.settings.descriptions.task_assigned',
  task_due: 'notifications.settings.descriptions.task_due',
  reply_received: 'notifications.settings.descriptions.reply_received',
  follow_ups_reassigned: 'notifications.settings.descriptions.follow_ups_reassigned',
  final_review_due: 'notifications.settings.descriptions.final_review_due',
  daily_summary: 'notifications.settings.descriptions.daily_summary',
  webhook_disabled: 'notifications.settings.descriptions.webhook_disabled',
  newsletter_complaint: 'notifications.settings.descriptions.newsletter_complaint',
} as const satisfies Record<NotificationType, string>;

/** Sent only to owners and admins (#137): other members never get them. */
const ADMIN_ONLY: ReadonlySet<NotificationType> = new Set(['webhook_disabled']);

/** Inställningar → Notiser (#96): the member's own on/off per type, saved on each toggle. */
export function NotificationSettingsPage() {
  const { t } = useTranslation();
  const preferences = useNotificationPreferences();
  const save = useSaveNotificationPreference();
  const [status, setStatus] = useState<'saved' | 'failed' | null>(null);
  const canManage = usePermission('org.settings.update');

  function toggle(preference: NotificationPreference) {
    setStatus(null);
    save.mutate(preference, {
      onSuccess: () => setStatus('saved'),
      onError: () => setStatus('failed'),
    });
  }

  return (
    <>
      <PageHeader title={t('settings.sections.notifications')} />
      <div className="notification-settings">
        <p className="notification-settings__intro">{t('notifications.settings.intro')}</p>
        {preferences.isPending ? (
          <RouteSkeleton />
        ) : preferences.isError ? (
          <div className="notification-settings__error" role="alert">
            <p>{t('notifications.loadFailed')}</p>
            <button type="button" className="button" onClick={() => void preferences.refetch()}>
              {t('common.retry')}
            </button>
          </div>
        ) : (
          <fieldset className="notification-settings__types">
            <legend className="visually-hidden">{t('notifications.settings.legend')}</legend>
            {preferences.data
              .filter((p) => p.type in LABEL_KEYS)
              .filter((p) => canManage || !ADMIN_ONLY.has(p.type))
              .map((preference) => (
                <PreferenceToggle
                  key={preference.type}
                  preference={preference}
                  onToggle={(enabled) => toggle({ type: preference.type, enabled })}
                />
              ))}
          </fieldset>
        )}
        <p
          className={`notification-settings__status${status === 'failed' ? ' notification-settings__status--failed' : ''}`}
          role="status"
        >
          {status === 'saved' && t('notifications.settings.saved')}
          {status === 'failed' && t('notifications.settings.failed')}
        </p>
      </div>
    </>
  );
}

function PreferenceToggle({
  preference,
  onToggle,
}: {
  preference: NotificationPreference;
  onToggle: (enabled: boolean) => void;
}) {
  const { t } = useTranslation();
  const inputId = useId();
  const descriptionId = useId();
  return (
    <div className="notification-settings__type">
      <input
        id={inputId}
        type="checkbox"
        role="switch"
        checked={preference.enabled}
        aria-describedby={descriptionId}
        onChange={(event) => onToggle(event.target.checked)}
      />
      <div>
        <label htmlFor={inputId} className="notification-settings__label">
          {t(LABEL_KEYS[preference.type])}
        </label>
        <p id={descriptionId} className="notification-settings__description">
          {t(DESCRIPTION_KEYS[preference.type])}
        </p>
      </div>
    </div>
  );
}
