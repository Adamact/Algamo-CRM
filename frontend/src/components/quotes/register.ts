import { registerRecordTab } from '@/features/record-page/recordTabs';

import { QuotesTab } from './QuotesTab';

// Offerter (#120): the deal's quotes with "Ny offert", and a company's across its deals.
registerRecordTab({
  id: 'quotes',
  entityTypes: ['deal', 'company'],
  labelKey: 'quotes.tab',
  order: 6,
  component: QuotesTab,
});
