import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useSearchParams } from 'react-router';

import { IMPORT_SHAPES, type ImportShape } from '@/api/imports';
import { PageHeader } from '@/components/shell/PageHeader';
import { ImportWizard, type ReadOnlyReason } from '@/features/import/wizard/ImportWizard';
import { useImportBatchQuery } from '@/features/import/wizard/useImportBatch';
import { ApiError } from '@/lib/api';
import { MOBILE_QUERY, useMediaQuery } from '@/lib/useMediaQuery';
import { useSession } from '@/lib/session';
import { orgPath, useOrg } from '@/org/useOrg';
import { usePermission } from '@/org/usePermission';

import '@/features/import/import.css';

const EDITABLE = new Set(['draft', 'planned']);
/** `&steg=granska` / `&steg=importera` (#58, #60). */
const STEPS: Record<string, number> = { granska: 3, importera: 4 };
/** The import runs or ran (#60): the wizard opens at step 4 "Importera". */
const COMMIT_STAGE = new Set([
  'committing',
  'committed',
  'partially_committed',
  'failed',
  'undoing',
  'undone',
]);

function shapeFrom(value: string | null): ImportShape {
  return IMPORT_SHAPES.find((shape) => shape === value) ?? 'companies';
}

/**
 * `/o/:orgSlug/importera` (#56). `?shape=` preselects what the rows are (the list
 * toolbars' "Importera"); `?batch=<id>` continues a draft after a reload, and
 * `&steg=granska` opens it at step 3 "Granska" (#58), `&steg=importera` at step 4 "Importera"
 * (#60). A batch that is importing or imported
 * opens at step 4 "Importera" (#60).
 */
export function ImportWizardPage() {
  const { t } = useTranslation();
  const allowed = usePermission('import');
  const isAdmin = usePermission('org.settings.update');
  const narrow = useMediaQuery(MOBILE_QUERY);
  const { organization } = useOrg();
  const session = useSession();
  const [params, setParams] = useSearchParams();
  const batchId = params.get('batch');
  const shapeParam = params.get('shape');
  const shape = shapeFrom(shapeParam);
  // A batch created in this tab keeps its wizard (and its files) when the URL changes.
  const [createdHere, setCreatedHere] = useState<string | null>(null);
  // Opening /importera again (⌘K, a list's "Importera") after a save starts a new wizard.
  const [round, setRound] = useState(0);
  const [seenBatchId, setSeenBatchId] = useState(batchId);
  if (batchId !== seenBatchId) {
    setSeenBatchId(batchId);
    if (batchId === null && createdHere !== null && seenBatchId === createdHere) {
      setCreatedHere(null);
      setRound(round + 1);
    }
  }
  const resuming = batchId !== null && batchId !== createdHere;
  const detail = useImportBatchQuery(organization.slug, batchId, allowed && resuming);
  const title = t('imports.wizard.title');

  let content;
  if (!allowed) {
    content = (
      <section className="state">
        <p role="alert">{t('imports.wizard.noPermission')}</p>
      </section>
    );
  } else if (resuming && detail.isPending) {
    content = (
      <p className="state" role="status">
        {t('imports.wizard.loading')}
      </p>
    );
  } else if (resuming && detail.isError) {
    const notFound = detail.error instanceof ApiError && detail.error.status === 404;
    content = (
      <section className="state">
        <p role="alert">{notFound ? t('imports.wizard.notFound') : t('errors.generic')}</p>
        <Link to={orgPath(organization.slug, '/importera')}>{t('imports.wizard.startNew')}</Link>
      </section>
    );
  } else {
    const loaded = resuming ? (detail.data ?? null) : null;
    let readOnlyReason: ReadOnlyReason | null = null;
    const commitStage = loaded !== null && COMMIT_STAGE.has(loaded.batch.status);
    if (loaded && !EDITABLE.has(loaded.batch.status) && !commitStage) {
      readOnlyReason = 'imports.errors.notEditable';
    } else if (loaded && loaded.batch.created_by_user_id !== session.data?.user.id && !isAdmin) {
      readOnlyReason = 'imports.wizard.readOnly';
    }
    content = (
      <ImportWizard
        key={resuming ? `batch-${batchId}` : `new-${round}`}
        detail={loaded}
        initialShape={shape}
        initialStep={commitStage ? 4 : (STEPS[params.get('steg') ?? ''] ?? 1)}
        readOnlyReason={readOnlyReason}
        onBatchCreated={(batch) => {
          setCreatedHere(batch.id);
          setParams(shapeParam ? { batch: batch.id, shape: shapeParam } : { batch: batch.id }, {
            replace: true,
          });
        }}
      />
    );
  }

  return (
    <>
      <PageHeader
        title={title}
        actions={
          allowed ? (
            <Link className="button" to={orgPath(organization.slug, '/importera/historik')}>
              {t('imports.history.title')}
            </Link>
          ) : undefined
        }
      />
      {narrow && (
        <p className="import-upload__notice" role="note">
          {t('imports.wizard.smallScreen')}
        </p>
      )}
      {content}
    </>
  );
}
