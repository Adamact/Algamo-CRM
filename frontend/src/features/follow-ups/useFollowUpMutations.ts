import { useQueryClient } from '@tanstack/react-query';
import { useCallback } from 'react';
import { useTranslation } from 'react-i18next';

import {
  type FollowUp,
  type FollowUpAction,
  followUpAction,
  type FollowUpActionResult,
  followUpsKey,
  undoFollowUpAction,
  useRefreshFollowUps,
} from '@/api/followUps';
import { useToast } from '@/components/toast/Toast';
import { ApiError } from '@/lib/api';
import { useOrg } from '@/org/useOrg';
import { intlLocale } from '@/i18n/locale';

/** `fre 4 dec`: how a due date reads in a toast or a row. */
export function shortDay(isoDate: string): string {
  const [year, month, day] = isoDate.split('-').map(Number);
  return new Intl.DateTimeFormat(intlLocale(), {
    weekday: 'short',
    day: 'numeric',
    month: 'short',
    timeZone: 'UTC',
  })
    .format(new Date(Date.UTC(year ?? 1970, (month ?? 1) - 1, day ?? 1)))
    .replace(/\./g, '');
}

const DONE_KEYS = {
  skip: 'followUps.actions.skipped',
  complete: 'followUps.actions.completed',
  'mark-replied': 'followUps.actions.markedReplied',
  reassign: 'followUps.actions.reassigned',
  'close-sequence': 'followUps.actions.sequenceClosed',
  'continue-sequence': 'followUps.actions.sequenceContinued',
  cancel: 'followUps.actions.cancelled',
} as const;

/**
 * Follow-up actions with their toast and **Ångra** (#91). `run` resolves with the result,
 * or with null when the row was already handled by someone else (the conflict toast is
 * shown and the lists refresh). Other errors are thrown for the dialog to show.
 */
export function useFollowUpMutations() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const queryClient = useQueryClient();
  const refreshTimelines = useRefreshFollowUps();
  const slug = organization.slug;

  const refresh = useCallback(
    () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: followUpsKey(slug) }),
        refreshTimelines(),
      ]),
    [queryClient, refreshTimelines, slug],
  );

  /** The toast after an action, with Ångra while the server still has the undo. */
  const announce = useCallback(
    (message: string, result: FollowUpActionResult) => {
      const token = result.undo_token;
      toast({
        message,
        duration: Math.max(result.undo_seconds, 5) * 1000,
        action: token
          ? {
              label: t('followUps.actions.undo'),
              onClick: async () => {
                try {
                  await undoFollowUpAction(slug, token);
                  toast({ message: t('followUps.actions.undone') });
                } catch {
                  toast({ message: t('followUps.actions.undoExpired') });
                }
                await refresh();
              },
            }
          : undefined,
      });
    },
    [refresh, slug, t, toast],
  );

  const run = useCallback(
    async (
      followUp: FollowUp,
      action: FollowUpAction,
      body: Record<string, unknown> = {},
    ): Promise<FollowUpActionResult | null> => {
      try {
        const result = await followUpAction(slug, followUp, action, body);
        announce(
          action === 'snooze'
            ? t('followUps.actions.snoozed', { date: shortDay(result.follow_up.due_date) })
            : t(DONE_KEYS[action]),
          result,
        );
        await refresh();
        return result;
      } catch (error) {
        if (error instanceof ApiError && ['stale_write', 'follow_up_state'].includes(error.code)) {
          toast({ message: t('followUps.actions.conflict') });
          await refresh();
          return null;
        }
        throw error;
      }
    },
    [announce, refresh, slug, t, toast],
  );

  return { run, announce, refresh };
}
