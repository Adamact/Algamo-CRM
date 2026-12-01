import { registerRecordHeaderAction } from '@/features/record-page/recordTabs';

import { FavoriteStar } from './FavoriteStar';
import './favorites.css';

// The favourite star in every record page header (#43).
registerRecordHeaderAction({
  id: 'favorite',
  entityTypes: ['company', 'person', 'deal'],
  render: ({ entity, record }) => <FavoriteStar targetType={entity} targetId={record.id} />,
});
