import { registerTimelineRenderer } from '@/components/timeline/renderers';
import { registerTimelineChip } from '@/components/timeline/TimelineFilters';
import { registerRecordTab } from '@/features/record-page/recordTabs';

import { NotesTab } from './NotesTab';
import { NoteTimelineItem, RelatedTimelineItem } from './timelineItems';

// Anteckningar (#40): the record tab, its timeline items, and the "Anteckningar" chip.
registerRecordTab({
  id: 'notes',
  entityTypes: ['company', 'person', 'deal'],
  labelKey: 'notes.tab',
  order: 10,
  component: NotesTab,
});
registerTimelineRenderer('note', NoteTimelineItem);
registerTimelineRenderer('related', RelatedTimelineItem);
registerTimelineChip({
  id: 'notes',
  labelKey: 'timeline.filters.notes',
  kinds: ['note'],
  order: 20,
});
