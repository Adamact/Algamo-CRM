import { registerRecordHeaderAction } from '@/features/record-page/recordTabs';

import { ExportPersonalDataButton } from './ExportPersonalDataButton';

// "Exportera personuppgifter" in the Kontaktperson page header (#115), org admins only.
registerRecordHeaderAction({
  id: 'gdpr-export',
  entityTypes: ['person'],
  render: ({ record }) => <ExportPersonalDataButton personId={record.id} />,
});
