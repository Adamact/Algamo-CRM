import { type DragEvent, type KeyboardEvent, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import type { ImportShape } from '@/api/imports';
import { TemplateDownloads } from '@/features/import/templates/TemplateDownloads';

import { FILE_ACCEPT, SourceCard } from './SourceCard';
import { isReady, MAX_SOURCES, type SourceDraft } from './sources';
import type { useSourceDrafts } from './useSourceDrafts';

interface UploadStepProps {
  drafts: ReturnType<typeof useSourceDrafts>;
  shape: ImportShape;
  name: string;
  onNameChange: (name: string) => void;
  guidePath: string;
  readOnly: boolean;
  saving: boolean;
  saveError: string | null;
  onNext: () => void;
  onCancel: () => void;
}

/** Step 1 "Ladda upp": files, sheets, header rows, encodings and what the rows are. */
export function UploadStep({
  drafts,
  shape,
  name,
  onNameChange,
  guidePath,
  readOnly,
  saving,
  saveError,
  onNext,
  onCancel,
}: UploadStepProps) {
  const { t } = useTranslation();
  const ids = useId();
  const input = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const { sources } = drafts;
  const full = sources.length >= MAX_SOURCES;
  const ready = sources.length > 0 && sources.every(isReady);

  function pick() {
    input.current?.click();
  }

  function onDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setDragging(false);
    const files = Array.from(event.dataTransfer.files);
    if (files.length > 0) void drafts.addFiles(files, shape);
  }

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      pick();
    }
  }

  function canAddSheet(source: SourceDraft): boolean {
    const used = sources.filter((item) => item.sha256 === source.sha256).length;
    return !full && source.sheets.length > used;
  }

  return (
    <section className="import-upload" aria-labelledby={`${ids}-heading`}>
      <h2 id={`${ids}-heading`} className="visually-hidden">
        {t('imports.wizard.steps.upload')}
      </h2>

      {!readOnly && (
        <>
          <input
            ref={input}
            type="file"
            multiple
            accept={FILE_ACCEPT}
            className="visually-hidden"
            tabIndex={-1}
            aria-label={t('imports.upload.dropzone')}
            onChange={(event) => {
              const files = Array.from(event.target.files ?? []);
              event.target.value = '';
              if (files.length > 0) void drafts.addFiles(files, shape);
            }}
          />
          {sources.length === 0 ? (
            <div
              role="button"
              tabIndex={0}
              className={`import-dropzone${dragging ? ' import-dropzone--active' : ''}`}
              aria-describedby={`${ids}-privacy`}
              onClick={pick}
              onKeyDown={onKeyDown}
              onDragOver={(event) => {
                event.preventDefault();
                setDragging(true);
              }}
              onDragLeave={() => setDragging(false)}
              onDrop={onDrop}
            >
              {t('imports.upload.dropzone')}
            </div>
          ) : null}
          <p id={`${ids}-privacy`} className="import-upload__privacy">
            {t('imports.upload.privacy')}{' '}
            <Link to={guidePath}>{t('imports.upload.readGuide')}</Link>
          </p>
          <TemplateDownloads />
        </>
      )}

      {drafts.notice && (
        <p className="import-upload__notice" role="alert">
          {t(drafts.notice)}
        </p>
      )}

      {sources.length > 0 && (
        <div
          className="import-upload__sources"
          onDragOver={readOnly ? undefined : (event) => event.preventDefault()}
          onDrop={readOnly || full ? undefined : onDrop}
        >
          {sources.map((source) => (
            <SourceCard
              key={source.key}
              source={source}
              readOnly={readOnly}
              canAddSheet={canAddSheet(source)}
              onChange={(options) => drafts.change(source.key, options)}
              onRemove={() => drafts.remove(source.key)}
              onAddSheet={() => drafts.addSheet(source.key)}
              onReselect={(file) => void drafts.reselect(source.key, file)}
            />
          ))}
          {!readOnly && (
            <button type="button" className="button" onClick={pick} disabled={full}>
              {t('imports.upload.addFile')}
            </button>
          )}
        </div>
      )}

      {sources.length > 0 && (
        <label className="import-upload__name">
          <span>{t('imports.upload.batchName')}</span>
          <input
            type="text"
            value={name}
            maxLength={200}
            disabled={readOnly}
            onChange={(event) => onNameChange(event.target.value)}
          />
        </label>
      )}

      {saveError && (
        <p className="import-upload__notice" role="alert">
          {saveError}
        </p>
      )}

      {!readOnly && (
        <div className="import-upload__actions">
          <button type="button" className="button" onClick={onCancel}>
            {t('imports.upload.cancel')}
          </button>
          <button
            type="button"
            className="button button--primary"
            disabled={!ready || saving}
            onClick={onNext}
          >
            {saving ? t('imports.upload.saving') : t('imports.upload.next')}
          </button>
        </div>
      )}
    </section>
  );
}
