import { registerTimelineRenderer } from '@/components/timeline/renderers';
import { registerTimelineChip } from '@/components/timeline/TimelineFilters';

import { MeetingTimelineItem } from './MeetingTimelineItem';

// Synced meetings on records (#127): the timeline items and the "Möten" chip.
registerTimelineRenderer('meeting', MeetingTimelineItem);
registerTimelineChip({
  id: 'meetings',
  labelKey: 'timeline.filters.meetings',
  kinds: ['meeting'],
  order: 27,
});
