import { useQueryClient } from '@tanstack/react-query';
import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { fetchTargets, importTargetsKey } from '@/features/import/mapping/targetsQuery';
import { useOrg } from '@/org/useOrg';
import { usePermission } from '@/org/usePermission';

import {
  buildTemplate,
  TEMPLATE_IDS,
  TEMPLATES,
  type TemplateFormat,
  type TemplateId,
} from './buildTemplate';

const TEMPLATE_LABELS = {
  kunder: 'imports.templates.kunder',
  kontaktpersoner: 'imports.templates.kontaktpersoner',
  affarer: 'imports.templates.affarer',
} as const satisfies Record<TemplateId, string>;

const FORMAT_LABELS = {
  xlsx: 'imports.templates.xlsx',
  csv: 'imports.templates.csv',
} as const satisfies Record<TemplateFormat, string>;

const FORMATS: readonly TemplateFormat[] = ['xlsx', 'csv'];

function save(blob: Blob, fileName: string) {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = fileName;
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

/**
 * "Ladda ner mall" (#57): Excel and CSV templates whose headers map 100 %, with the
 * organization's own custom fields, options and stages when the user may import.
 */
export function TemplateDownloads() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const queryClient = useQueryClient();
  const canImport = usePermission('import');
  const headingId = useId();
  const [busy, setBusy] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);

  async function download(id: TemplateId, format: TemplateFormat) {
    setBusy(`${id}-${format}`);
    setFailed(false);
    try {
      const { shape } = TEMPLATES[id];
      let targets = null;
      if (canImport) {
        try {
          const byShape = await queryClient.fetchQuery({
            queryKey: importTargetsKey(organization.slug, [shape]),
            queryFn: () => fetchTargets(organization.slug, [shape]),
          });
          targets = byShape[shape] ?? null;
        } catch {
          // The standard columns still make a working template.
          targets = null;
        }
      }
      const { fileName, blob } = await buildTemplate(id, format, targets);
      save(blob, fileName);
    } catch {
      setFailed(true);
    } finally {
      setBusy(null);
    }
  }

  return (
    <section className="import-templates" aria-labelledby={headingId}>
      <h3 id={headingId}>{t('imports.templates.title')}</h3>
      <p className="import-map__hint">{t('imports.templates.intro')}</p>
      <ul>
        {TEMPLATE_IDS.map((id) => (
          <li key={id}>
            <span>{t(TEMPLATE_LABELS[id])}</span>
            {FORMATS.map((format) => (
              <button
                key={format}
                type="button"
                className="button button--small"
                disabled={busy !== null}
                aria-label={t('imports.templates.download', {
                  template: t(TEMPLATE_LABELS[id]),
                  format: t(FORMAT_LABELS[format]),
                })}
                onClick={() => void download(id, format)}
              >
                {t(FORMAT_LABELS[format])}
              </button>
            ))}
          </li>
        ))}
      </ul>
      {failed && (
        <p className="import-upload__notice" role="alert">
          {t('imports.templates.failed')}
        </p>
      )}
    </section>
  );
}
