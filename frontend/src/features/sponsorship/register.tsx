import { useTranslation } from 'react-i18next';

import type { Deal } from '@/api/deals';
import { registerCardField } from '@/features/kanban/cardFields';
import { registerRecordTab } from '@/features/record-page/recordTabs';

import { SponsorshipTab } from './SponsorshipTab';

/** Paket and Säsong on sponsorship cards in the kanban (#45). */
function PackageAndSeason({ deal }: { deal: Deal }) {
  const { t } = useTranslation();
  const parts = [
    deal.sponsorship_package
      ? deal.sponsorship_package.is_active
        ? deal.sponsorship_package.name
        : t('sponsorship.inactive', { name: deal.sponsorship_package.name })
      : null,
    deal.season ?? null,
  ].filter(Boolean);
  if (parts.length === 0) return null;
  return <span className="sponsorship__card">{parts.join(' · ')}</span>;
}

// Sponsring (#49): the deal tab (sponsorship pipelines only) and the kanban card field.
registerRecordTab({
  id: 'sponsorship',
  entityTypes: ['deal'],
  labelKey: 'sponsorship.tab',
  order: 5,
  component: SponsorshipTab,
  isVisible: (record) => record.pipeline_kind === 'sponsorship',
});
registerCardField('sponsorship', PackageAndSeason);
