import { registerRecordHeaderAction } from '@/features/record-page/recordTabs';

import { EmailBackfillButton } from './EmailBackfillButton';

// **Hämta e-posthistorik** in the Kontaktperson page header (#79).
registerRecordHeaderAction({
  id: 'email-backfill',
  entityTypes: ['person'],
  render: ({ record }) => <EmailBackfillButton personId={record.id} />,
});
