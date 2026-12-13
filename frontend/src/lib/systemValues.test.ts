import { afterEach, describe, expect, it } from 'vitest';

import i18n from '@/i18n';

import { localizeNamed, localizeOption, localizePipeline, systemLabel } from './systemValues';

describe('system-defined values (#134)', () => {
  afterEach(async () => {
    await i18n.changeLanguage('sv');
  });

  it('shows a seeded value in the UI language', async () => {
    await i18n.changeLanguage('en');
    expect(systemLabel(i18n.t, 'stages.meeting_booked', 'Möte bokat')).toBe('Meeting booked');
    await i18n.changeLanguage('sv');
    expect(systemLabel(i18n.t, 'stages.meeting_booked', 'Meeting booked')).toBe('Möte bokat');
  });

  it('shows a renamed or unknown value exactly as stored', async () => {
    await i18n.changeLanguage('en');
    expect(systemLabel(i18n.t, null, 'Het lead')).toBe('Het lead');
    expect(systemLabel(i18n.t, 'stages.does_not_exist', 'Egen')).toBe('Egen');
  });

  it('localizes a pipeline with its stages, and options', async () => {
    await i18n.changeLanguage('en');
    const pipeline = localizePipeline(i18n.t, {
      name: 'Försäljning',
      system_key: 'pipelines.sales_b2b',
      stages: [
        { name: 'Vunnen', system_key: 'stages.won' },
        { name: 'Het lead', system_key: null },
      ],
    });
    expect(pipeline.name).toBe('Sales');
    expect(pipeline.stages.map((s) => s.name)).toEqual(['Won', 'Het lead']);
    expect(localizeNamed(i18n.t, { name: 'Egen', system_key: null }).name).toBe('Egen');
    expect(
      localizeOption(i18n.t, {
        label: 'Ej aktuell',
        system_key: 'options.company.status.not_relevant',
      }).label,
    ).toBe('Not relevant');
    // A fixed option has no label of its own: it stays as it is.
    expect(localizeOption(i18n.t, { label_key: 'x', system_key: null })).toEqual({
      label_key: 'x',
      system_key: null,
    });
  });
});
