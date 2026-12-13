import type { TFunction } from 'i18next';

import type { AppNotification } from '@/api/notifications';
import { TIME_ZONE } from '@/lib/format';
import { intlLocale } from '@/i18n/locale';

/**
 * The sentence of a notification, rendered now from its type, counts and names, so the same
 * row reads in every UI language (#96).
 */
export function notificationText(t: TFunction, notification: AppNotification): string {
  const { params } = notification;
  const actor = notification.actor_name ?? t('notifications.someone');
  // The server leaves out the name of a deleted record. A live record can lack a name too
  // (a contact with neither a name nor an email), so that one gets a neutral word.
  const name = notification.entity_deleted
    ? t('notifications.deletedRecord')
    : (notification.entity_name ?? t('notifications.unnamedRecord'));

  switch (notification.type) {
    case 'task_assigned':
      return t('notifications.text.taskAssigned', { actor, title: name });
    case 'task_due':
      return t('notifications.text.taskDue', { title: name });
    case 'reply_received':
      return t('notifications.text.replyReceived', { name });
    case 'follow_ups_reassigned':
      // A handover (#31) moves records; a reassignment (#90, #91) moves follow-ups.
      return params.records !== undefined
        ? t('notifications.text.recordsHandedOver', { actor, count: params.records })
        : t('notifications.text.followUpsReassigned', { actor, count: params.count ?? 1 });
    case 'final_review_due':
      return t('notifications.text.finalReviewDue', { count: params.count ?? 1 });
    case 'daily_summary': {
      const overdue = params.overdue ?? 0;
      const values = {
        due: params.due ?? 0,
        tasks: t('notifications.text.tasksToDo', { count: params.tasks ?? 0 }),
      };
      return overdue > 0
        ? t('notifications.text.dailySummary', {
            ...values,
            overdue: t('notifications.text.overdue', { count: overdue }),
          })
        : t('notifications.text.dailySummaryNoOverdue', values);
    }
    case 'webhook_disabled':
      return t('notifications.text.webhookDisabled', { name });
    case 'newsletter_complaint':
      return t('notifications.text.newsletterComplaint', { name });
    default:
      // A type this version of the app does not know yet.
      return t('notifications.text.generic');
  }
}

const MINUTE_MS = 60_000;
const HOUR_MS = 60 * MINUTE_MS;
const DAY_MS = 24 * HOUR_MS;

/** `Nyss`, `för 5 min sedan`, `för 3 tim sedan`, then `3 dec` (`3 dec 2025` another year). */
export function notificationTime(
  t: TFunction,
  createdAt: string,
  now: Date = new Date(),
  timeZone: string = TIME_ZONE,
): string {
  const created = new Date(createdAt);
  const ago = now.getTime() - created.getTime();
  if (ago < MINUTE_MS) return t('notifications.justNow');
  if (ago < HOUR_MS) return t('notifications.minutesAgo', { count: Math.floor(ago / MINUTE_MS) });
  if (ago < DAY_MS) return t('notifications.hoursAgo', { count: Math.floor(ago / HOUR_MS) });
  const year = (date: Date) =>
    new Intl.DateTimeFormat('sv-SE', { timeZone, year: 'numeric' }).format(date);
  return new Intl.DateTimeFormat(intlLocale(), {
    timeZone,
    day: 'numeric',
    month: 'short',
    ...(year(created) === year(now) ? {} : { year: 'numeric' }),
  })
    .format(created)
    .replace(/\./g, '');
}
