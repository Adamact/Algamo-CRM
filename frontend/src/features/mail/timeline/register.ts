import { registerTimelineRenderer } from '@/components/timeline/renderers';
import { registerTimelineChip } from '@/components/timeline/TimelineFilters';
import { registerRecordTab } from '@/features/record-page/recordTabs';

import { EmailTimelineItem } from './EmailTimelineItem';
import { RecordEmailTab } from './RecordEmailTab';

// Synced email on records (#80): the E-post tab, the timeline items and the "E-post" chip.
registerRecordTab({
  id: 'email',
  entityTypes: ['company', 'person', 'deal'],
  labelKey: 'mail.timeline.tab',
  order: 12,
  component: RecordEmailTab,
});
registerTimelineRenderer('email', EmailTimelineItem);
registerTimelineChip({
  id: 'email',
  labelKey: 'timeline.filters.email',
  kinds: ['email'],
  order: 25,
});
