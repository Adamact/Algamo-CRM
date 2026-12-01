import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { EntityField } from '@/api/meta';
import { metaField } from '@/test/metaFields';

import { TierSuggestionChip } from './TierSuggestionChip';

const TIER: EntityField = {
  ...metaField('company', 'cf_estimated_tier', 'select'),
  label: 'Uppskattad nivå',
  custom_key: 'estimated_tier',
  options: [
    { value: 'tier_100', label: '100 fakturor/mån', is_active: true },
    { value: 'tier_300', label: '300 fakturor/mån', is_active: true },
  ],
  hint: {
    kind: 'attestro_tier',
    source_field: 'cf_invoices_per_month',
    tiers: [
      { max: 100, value: 'tier_100' },
      { max: 300, value: 'tier_300' },
    ],
    above: 'enterprise',
  },
} as EntityField;

describe('TierSuggestionChip (#48)', () => {
  it('suggests from the volume and only Använd sets it', () => {
    const onUse = vi.fn();
    render(
      <TierSuggestionChip field={TIER} values={{ cf_invoices_per_month: 250 }} onUse={onUse} />,
    );
    expect(screen.getByText('Förslag: 300 fakturor/mån')).toBeInTheDocument();
    expect(onUse).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Använd' }));
    expect(onUse).toHaveBeenCalledWith('tier_300');
  });

  it('is hidden without a volume, when already chosen, or without the hint', () => {
    const { rerender, container } = render(
      <TierSuggestionChip field={TIER} values={{}} onUse={vi.fn()} />,
    );
    expect(container).toBeEmptyDOMElement();
    rerender(
      <TierSuggestionChip
        field={TIER}
        values={{ cf_invoices_per_month: 250, cf_estimated_tier: 'tier_300' }}
        onUse={vi.fn()}
      />,
    );
    expect(container).toBeEmptyDOMElement();
    rerender(
      <TierSuggestionChip
        field={{ ...TIER, hint: null }}
        values={{ cf_invoices_per_month: 250 }}
        onUse={vi.fn()}
      />,
    );
    expect(container).toBeEmptyDOMElement();
  });
});
