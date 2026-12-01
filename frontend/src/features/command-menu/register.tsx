import { useEffect, useMemo } from 'react';
import { useTranslation } from 'react-i18next';

import { useFavoriteActions, useFavorites } from '@/api/favorites';
import { setCommandRecord } from '@/components/command-menu/registry';
import { useToast } from '@/components/toast/Toast';
import { requestRecordAction } from '@/features/record-page/recordActions';
import { registerRecordHeaderAction, type RecordTabProps } from '@/features/record-page/recordTabs';
import { rememberRecord } from '@/lib/recentRecords';
import { useSession } from '@/lib/session';
import { useOrg } from '@/org/useOrg';

import { registerKunderCommands } from './kunderCommands';

function recordName(props: RecordTabProps): string {
  const row = props.record as Record<string, unknown>;
  if (typeof row.name === 'string') return row.name;
  return [row.first_name, row.last_name].filter((x) => typeof x === 'string' && x).join(' ');
}

/**
 * Publishes the open record to ⌘K (#51) for its commands, and remembers the visit for
 * Senast besökta. Renders nothing.
 */
function RecordCommandBinder(props: RecordTabProps) {
  const { t } = useTranslation();
  const toast = useToast();
  const { organization } = useOrg();
  const session = useSession();
  const favorites = useFavorites();
  const actions = useFavoriteActions();
  const { entity, record } = props;
  const userId = session.data?.user.id;
  const favorite = (favorites.data ?? []).find(
    (f) => f.target_type === entity && f.target_id === record.id,
  );
  const name = recordName(props);

  useEffect(() => {
    if (userId && !record.deleted_at) rememberRecord(userId, organization.id, record.id);
  }, [userId, organization.id, record.id, record.deleted_at]);

  const value = useMemo(
    () => ({
      entityType: entity,
      id: record.id,
      name,
      isFavorite: Boolean(favorite),
      toggleFavorite: async () => {
        if (favorite) await actions.remove(favorite.id);
        else await actions.add(entity, record.id);
      },
      newNote: () => requestRecordAction('newNote'),
      copyLink: async () => {
        try {
          await navigator.clipboard.writeText(window.location.href);
          toast({ message: t('commandMenu.linkCopied') });
        } catch {
          toast({ message: t('errors.generic') });
        }
      },
    }),
    [entity, record.id, name, favorite, actions, toast, t],
  );

  useEffect(() => {
    setCommandRecord(value);
    return () => setCommandRecord(null);
  }, [value]);
  return null;
}

// ⌘K (#51): the record context and the Kunder commands.
registerRecordHeaderAction({
  id: 'command-record',
  entityTypes: ['company', 'person', 'deal'],
  render: (props) => <RecordCommandBinder {...props} />,
});
registerKunderCommands();
