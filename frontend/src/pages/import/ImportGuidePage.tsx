import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import { PageHeader } from '@/components/shell/PageHeader';
import { TemplateDownloads } from '@/features/import/templates/TemplateDownloads';
import { GUIDE_EXPORT_PATHS } from '@/features/import/guide/guideExportPaths';
import { orgPath, useOrg } from '@/org/useOrg';

import '@/features/import/import.css';

const FIND_ITEMS = [
  'imports.guide.find.excel',
  'imports.guide.find.outlook',
  'imports.guide.find.google',
  'imports.guide.find.notes',
  'imports.guide.find.quotes',
  'imports.guide.find.cards',
  'imports.guide.find.signatures',
] as const;

const CLEAN_ITEMS = [
  'imports.guide.clean.oneRow',
  'imports.guide.clean.oneColumn',
  'imports.guide.clean.notes',
  'imports.guide.clean.private',
  'imports.guide.clean.sensitive',
] as const;

const IMPORT_ITEMS = [
  'imports.guide.import.oneImport',
  'imports.guide.import.policy',
  'imports.guide.import.testRun',
] as const;

const AFTER_ITEMS = [
  'imports.guide.after.check',
  'imports.guide.after.delete',
  'imports.guide.after.neverUploaded',
] as const;

const SPONSOR_ITEMS = ['imports.guide.sponsors.columns', 'imports.guide.sponsors.owner'] as const;

/** `/o/:orgSlug/importera/guide`: "Så samlar du ihop dina kunduppgifter" (#56). */
export function ImportGuidePage() {
  const { t } = useTranslation();
  const { organization } = useOrg();

  return (
    <article className="import-guide">
      <PageHeader title={t('imports.guide.title')} />
      <p className="import-guide__intro">{t('imports.guide.intro')}</p>
      <p>
        <Link to={orgPath(organization.slug, '/importera')}>{t('imports.guide.backToImport')}</Link>
      </p>

      <section aria-labelledby="guide-find">
        <h2 id="guide-find">{t('imports.guide.find.title')}</h2>
        <p>{t('imports.guide.find.intro')}</p>
        <ul className="import-guide__checklist">
          {FIND_ITEMS.map((key) => (
            <li key={key}>
              <label>
                <input type="checkbox" /> {t(key)}
              </label>
            </li>
          ))}
        </ul>
      </section>

      <section aria-labelledby="guide-export">
        <h2 id="guide-export">{t('imports.guide.export.title')}</h2>
        <p>{t('imports.guide.export.intro')}</p>
        <dl className="import-guide__paths">
          {GUIDE_EXPORT_PATHS.map((path) => (
            <div key={path.id}>
              <dt>{t(path.titleKey)}</dt>
              <dd>{t(path.pathKey)}</dd>
            </div>
          ))}
        </dl>
        <p className="import-guide__note">{t('imports.guide.export.note')}</p>
      </section>

      <GuideList id="guide-clean" titleKey="imports.guide.clean.title" items={CLEAN_ITEMS} />
      <GuideList id="guide-import" titleKey="imports.guide.import.title" items={IMPORT_ITEMS} />
      <GuideList id="guide-after" titleKey="imports.guide.after.title" items={AFTER_ITEMS} />
      <GuideList
        id="guide-sponsors"
        titleKey="imports.guide.sponsors.title"
        items={SPONSOR_ITEMS}
      />

      <section aria-labelledby="guide-templates">
        <h2 id="guide-templates">{t('imports.guide.templates.title')}</h2>
        <p>{t('imports.guide.templates.intro')}</p>
        <TemplateDownloads />
      </section>
    </article>
  );
}

type ListTitleKey =
  | 'imports.guide.clean.title'
  | 'imports.guide.import.title'
  | 'imports.guide.after.title'
  | 'imports.guide.sponsors.title';

type ListItemKey =
  | (typeof CLEAN_ITEMS)[number]
  | (typeof IMPORT_ITEMS)[number]
  | (typeof AFTER_ITEMS)[number]
  | (typeof SPONSOR_ITEMS)[number];

function GuideList({
  id,
  titleKey,
  items,
}: {
  id: string;
  titleKey: ListTitleKey;
  items: readonly ListItemKey[];
}) {
  const { t } = useTranslation();
  return (
    <section aria-labelledby={id}>
      <h2 id={id}>{t(titleKey)}</h2>
      <ul>
        {items.map((key) => (
          <li key={key}>{t(key)}</li>
        ))}
      </ul>
    </section>
  );
}
