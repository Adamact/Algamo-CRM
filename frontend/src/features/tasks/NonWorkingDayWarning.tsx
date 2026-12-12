import { useTranslation } from 'react-i18next';

import { type NonWorkingReason, useCalendarDay } from '@/api/calendar';
import { HOLIDAY_LABEL_KEYS, type HolidayKey } from '@/lib/holidays';
import { intlLocale } from '@/i18n/locale';

/** "Julafton", "lördag" or the organization's own label; null when the day has no name. */
function useReasonName(date: string, reason: NonWorkingReason | null): string | null {
  const { t } = useTranslation();
  if (!reason) return null;
  if (reason.kind === 'org') return reason.label;
  if (reason.kind === 'weekend') {
    return new Intl.DateTimeFormat(intlLocale(), { weekday: 'long', timeZone: 'UTC' }).format(
      new Date(`${date}T12:00:00Z`),
    );
  }
  const key = reason.key && HOLIDAY_LABEL_KEYS[reason.key as HolidayKey];
  return key ? t(key) : null;
}

/**
 * Under a due-date field (#94): "Det här är en ledig dag (Julafton). Välj ändå?" when the
 * picked date is not a working day in the organization's calendar. The date is never
 * blocked: Välj ändå keeps it, Välj annat datum clears it.
 */
export function NonWorkingDayWarning({
  date,
  accepted,
  onAccept,
  onChange,
}: {
  date: string;
  accepted: boolean;
  onAccept: () => void;
  onChange: () => void;
}) {
  const { t } = useTranslation();
  const day = useCalendarDay(date || null);
  const name = useReasonName(date, day.data?.reason ?? null);
  if (!date || accepted || !day.data || day.data.is_working) return null;
  return (
    <div role="status" className="tasks__non-working">
      <span>{name ? t('tasks.nonWorking.named', { name }) : t('tasks.nonWorking.unnamed')}</span>
      <button type="button" className="button" onClick={onAccept}>
        {t('tasks.nonWorking.keep')}
      </button>
      <button type="button" className="button" onClick={onChange}>
        {t('tasks.nonWorking.change')}
      </button>
    </div>
  );
}
