import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router';

import type { OptionObject } from '@/api/settingsKunder';
import { PageHeader } from '@/components/shell/PageHeader';
import { CustomFieldsSection } from '@/features/settings/fields/CustomFieldsSection';
import { OptionFields } from '@/features/settings/fields/OptionEditor';
import {
  fieldSettingsSections,
  registerFieldSettingsSection,
} from '@/features/settings/fields/fieldSettingsSlots';
import { TagManager } from '@/features/settings/fields/TagManager';

import '@/features/settings/kunder-settings.css';

const TABS = {
  company: 'kunderSettings.fields.tabs.company',
  person: 'kunderSettings.fields.tabs.person',
  deal: 'kunderSettings.fields.tabs.deal',
  tags: 'kunderSettings.fields.tabs.tags',
} as const;

type Tab = keyof typeof TABS;
const OBJECTS: OptionObject[] = ['company', 'person', 'deal'];

for (const objectType of OBJECTS) {
  registerFieldSettingsSection({
    id: 'select-options',
    objectType,
    order: 10,
    render: () => <OptionFields objectType={objectType} />,
  });
  // Anpassade fält (#47).
  registerFieldSettingsSection({
    id: 'custom-fields',
    objectType,
    order: 20,
    render: () => <CustomFieldsSection objectType={objectType} />,
  });
}

function isTab(value: string | null): value is Tab {
  return value !== null && Object.hasOwn(TABS, value);
}

/**
 * Inställningar → Fält och taggar (#46): tabs Företag, Kontaktpersoner, Affärer and
 * Taggar (`?flik=`). Object tabs render their registered sections (fieldSettingsSlots).
 */
export function FieldsSettingsPage() {
  const { t } = useTranslation();
  const [search, setSearch] = useSearchParams();
  const requested = search.get('flik');
  const tab: Tab = isTab(requested) ? requested : 'company';

  function choose(next: Tab) {
    const params = new URLSearchParams(search);
    params.set('flik', next);
    setSearch(params, { replace: true });
  }

  return (
    <>
      <PageHeader title={t('kunderSettings.fields.title')} />
      <div className="kunder-settings">
        <div className="kunder-settings__tabs" role="tablist">
          {(Object.keys(TABS) as Tab[]).map((value) => (
            <button
              key={value}
              type="button"
              role="tab"
              aria-selected={tab === value}
              onClick={() => choose(value)}
            >
              {t(TABS[value])}
            </button>
          ))}
        </div>
        <div role="tabpanel" className="kunder-settings">
          {tab === 'tags' ? (
            <TagManager />
          ) : (
            fieldSettingsSections(tab).map((section) => (
              <div key={section.id} className="kunder-settings">
                {section.render()}
              </div>
            ))
          )}
        </div>
      </div>
    </>
  );
}
