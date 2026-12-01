import { registerRecordHeaderAction } from '@/features/record-page/recordTabs';

import { ErasePersonButton } from './ErasePersonButton';
import { ExportPersonalDataButton } from './ExportPersonalDataButton';

// "Exportera personuppgifter" in the Kontaktperson page header (#115), org admins only.
registerRecordHeaderAction({
  id: 'gdpr-export',
  entityTypes: ['person'],
  render: ({ record }) => <ExportPersonalDataButton personId={record.id} />,
});

function personName(record: Record<string, unknown>): string | null {
  const name = [record.first_name, record.last_name]
    .filter((part): part is string => typeof part === 'string' && part.trim() !== '')
    .join(' ');
  return name || null;
}

// "Radera permanent (GDPR)" (#116), org admins only; also for soft-deleted contacts.
registerRecordHeaderAction({
  id: 'gdpr-erase',
  entityTypes: ['person'],
  render: ({ record }) => <ErasePersonButton personId={record.id} name={personName(record)} />,
});
