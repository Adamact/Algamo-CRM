import { registerRecordHeaderAction } from '@/features/record-page/recordTabs';

import { MergeActions } from './MergeActions';

// The Dubbletter epic (#63): merging from a record page and undoing merges into it.
registerRecordHeaderAction({
  id: 'merge',
  entityTypes: ['company', 'person'],
  render: ({ entity, record }) =>
    record.redirect_to || record.deleted_at ? null : (
      <MergeActions entity={entity as 'company' | 'person'} recordId={record.id} />
    ),
});
