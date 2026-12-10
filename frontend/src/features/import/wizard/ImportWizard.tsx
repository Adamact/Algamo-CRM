import { useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router';

import {
  cancelImportBatch,
  type ImportBatch,
  type ImportBatchDetail,
  type ImportShape,
} from '@/api/imports';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { orgPath, useOrg } from '@/org/useOrg';

import { MappingStep, type Mappings } from '@/features/import/mapping/MappingStep';
import { ReviewStep } from '@/features/import/review/ReviewStep';
import { invalidateStagedRows } from '@/features/import/review/useStagedRows';

import { CancelImportDialog } from './CancelImportDialog';
import { batchDate } from './labels';
import { getParseClient } from './parseClientInstance';
import { draftFromSaved, fileCount } from './sources';
import { Stepper } from './Stepper';
import { importBatchKey, saveBatch } from './useImportBatch';
import { UploadStep } from './UploadStep';
import { useSourceDrafts } from './useSourceDrafts';

/** Where "Avbryt" goes: the list the import was started for. */
const LIST_PATHS = {
  companies: '/companies',
  contacts: '/people',
  contacts_with_company: '/people',
  deals_with_company_contact: '/deals',
} as const satisfies Record<ImportShape, string>;

export type ReadOnlyReason = 'imports.wizard.readOnly' | 'imports.errors.notEditable';

interface ImportWizardProps {
  detail: ImportBatchDetail | null;
  initialShape: ImportShape;
  /** 3 opens a saved batch at "Granska" (`?steg=granska`); otherwise "Ladda upp". */
  initialStep?: number;
  readOnlyReason: ReadOnlyReason | null;
  /** The batch was created in this tab: its id goes into the URL (`?batch=`). */
  onBatchCreated: (batch: ImportBatch) => void;
}

/**
 * The import wizard (#56): the stepper, step 1 "Ladda upp" (the batch is created on
 * "Nästa"; until then nothing is sent), step 2 "Mappa kolumner" (#57), which stages
 * the mapped columns, and step 3 "Granska" (#58). Step 4 "Importera" comes with #60.
 */
export function ImportWizard({
  detail,
  initialShape,
  initialStep = 1,
  readOnlyReason,
  onBatchCreated,
}: ImportWizardProps) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { organization } = useOrg();
  const slug = organization.slug;
  const drafts = useSourceDrafts(() => (detail?.sources ?? []).map(draftFromSaved));
  const [batch, setBatch] = useState<ImportBatch | null>(detail?.batch ?? null);
  const [startedAt] = useState(() => new Date());
  const [typedName, setTypedName] = useState<string | null>(detail?.batch.name ?? null);
  const [step, setStep] = useState(detail ? initialStep : 1);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [mappings, setMappings] = useState<Mappings>({});

  const files = fileCount(drafts.sources);
  const autoName =
    files > 1
      ? t('imports.upload.mergeName', { count: files })
      : t('imports.upload.defaultName', { date: batchDate(startedAt, organization.time_zone) });
  const name = typedName ?? autoName;
  const shape = drafts.sources.at(-1)?.shape ?? initialShape;

  async function next() {
    setSaving(true);
    setSaveError(null);
    try {
      const result = await saveBatch(
        slug,
        batch,
        name.trim() || autoName,
        drafts.sources,
        drafts.removedIds,
        (created) => {
          setBatch(created);
          onBatchCreated(created);
        },
      );
      setBatch(result.batch);
      drafts.markSaved(result.saved);
      void queryClient.invalidateQueries({ queryKey: importBatchKey(slug, result.batch.id) });
      setStep(2);
    } catch (error) {
      setSaveError(error instanceof ApiError ? errorMessage(error) : t('errors.generic'));
    } finally {
      setSaving(false);
    }
  }

  async function cancel() {
    setCancelling(true);
    try {
      if (batch) await cancelImportBatch(slug, batch.id);
    } catch (error) {
      setCancelling(false);
      setConfirming(false);
      setSaveError(error instanceof ApiError ? errorMessage(error) : t('errors.generic'));
      return;
    }
    getParseClient().cancel();
    void navigate(orgPath(slug, LIST_PATHS[initialShape]));
  }

  return (
    <div className="import-wizard">
      <Stepper current={step} />
      {readOnlyReason && (
        <p className="import-upload__notice" role="status">
          {t(readOnlyReason)}
        </p>
      )}
      {step === 1 ? (
        <UploadStep
          drafts={drafts}
          shape={shape}
          name={name}
          onNameChange={setTypedName}
          guidePath={orgPath(slug, '/importera/guide')}
          readOnly={readOnlyReason !== null}
          saving={saving}
          saveError={saveError}
          onNext={() => void next()}
          onCancel={() => setConfirming(true)}
        />
      ) : step === 2 && batch ? (
        <MappingStep
          slug={slug}
          batch={batch}
          sources={drafts.sources}
          mappings={mappings}
          readOnly={readOnlyReason !== null}
          onMappingsChange={setMappings}
          onBatchChange={setBatch}
          onBack={() => setStep(1)}
          onCancel={() => setConfirming(true)}
          onStaged={() => {
            void queryClient.invalidateQueries({ queryKey: importBatchKey(slug, batch.id) });
            void invalidateStagedRows(queryClient, slug, batch.id);
            setStep(3);
          }}
        />
      ) : step === 3 && batch ? (
        <ReviewStep
          slug={slug}
          batch={batch}
          readOnly={readOnlyReason !== null}
          onBack={() => setStep(2)}
          onCancel={() => setConfirming(true)}
          onNext={() => setStep(4)}
        />
      ) : (
        <section className="import-step" aria-labelledby="import-commit-heading">
          <h2 id="import-commit-heading">{t('imports.wizard.steps.commit')}</h2>
          <p>{t('imports.wizard.commitComingSoon')}</p>
          <div className="import-upload__actions">
            <button type="button" className="button" onClick={() => setStep(3)}>
              {t('imports.wizard.back')}
            </button>
            <button type="button" className="button" onClick={() => setConfirming(true)}>
              {t('imports.upload.cancel')}
            </button>
          </div>
        </section>
      )}
      {confirming && (
        <CancelImportDialog
          busy={cancelling}
          onConfirm={() => void cancel()}
          onKeep={() => setConfirming(false)}
        />
      )}
    </div>
  );
}
