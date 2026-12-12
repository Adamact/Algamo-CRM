import { describe, expect, it } from 'vitest';

import type { EntityField } from '@/api/meta';
import i18n from '@/i18n';
import { operatorsFor } from '@/lib/filters';

import { describeFilter } from './FilterBar';

const t = i18n.t.bind(i18n) as unknown as (key: string) => string;

function field(name: string, options: EntityField['options']): EntityField {
  return {
    name,
    type: 'select',
    label_key: `fields.person.${name}.label`,
    group_key: null,
    editor: null,
    sortable: false,
    filterable: true,
    editable: false,
    default_visible: false,
    width: null,
    computed: false,
    options,
    filter_kind: 'select',
  };
}

describe('describeFilter', () => {
  it('translates static options that only carry a label_key (#280)', () => {
    const newsletter = field('newsletter_status', [
      {
        value: 'suppressed',
        label_key: 'fields.person.newsletter_status.suppressed',
        is_active: true,
      },
      { value: 'none', label_key: 'fields.person.newsletter_status.none', is_active: true },
    ]);
    const text = describeFilter(
      { field: 'newsletter_status', op: 'any_of', value: ['suppressed', 'none'] },
      newsletter,
      t,
    );
    expect(text).toBe(
      `${t('fields.person.newsletter_status.label')}: ${t('recordTable.ops.any_of')} ` +
        `${t('fields.person.newsletter_status.suppressed')}, ${t('fields.person.newsletter_status.none')}`,
    );
    expect(text).not.toMatch(/suppressed|\bnone\b/);
  });

  it("uses an organization option's own label", () => {
    const status = field('outreach_status', [
      { value: 'contacted', label: 'Kontaktad', is_active: true },
    ]);
    expect(
      describeFilter({ field: 'outreach_status', op: 'any_of', value: ['contacted'] }, status, t),
    ).toMatch(/Kontaktad$/);
  });

  it('falls back to the raw value for an option the field does not list', () => {
    const status = field('outreach_status', []);
    expect(
      describeFilter({ field: 'outreach_status', op: 'any_of', value: ['gone'] }, status, t),
    ).toMatch(/gone$/);
  });
});

describe('operatorsFor', () => {
  it('offers no "är tom" on a field every row has a value in (Nyhetsbrev)', () => {
    expect(operatorsFor({ filter_kind: 'select' })).toEqual([
      'any_of',
      'none_of',
      'empty',
      'not_empty',
    ]);
    expect(operatorsFor({ filter_kind: 'select', always_set: true })).toEqual([
      'any_of',
      'none_of',
    ]);
  });
});
