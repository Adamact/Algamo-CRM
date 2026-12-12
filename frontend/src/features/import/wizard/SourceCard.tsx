import { useId } from 'react';
import { useTranslation } from 'react-i18next';

import { IMPORT_SHAPES, type ImportShape } from '@/api/imports';
import type { CsvEncoding, Delimiter } from '@/features/import/parse/types';

import {
  DELIMITER_CHOICES,
  DELIMITER_LABELS,
  ENCODING_CHOICES,
  ENCODING_LABELS,
  formatFileSize,
  KIND_LABELS,
  SHAPE_HINTS,
  SHAPE_LABELS,
} from './labels';
import { PREVIEW_ROWS, type SourceDraft } from './sources';

export const FILE_ACCEPT = '.csv,.tsv,.txt,.xlsx,.xlsm,.xls';

export type SourceOptions = Partial<
  Pick<SourceDraft, 'sheetName' | 'encoding' | 'delimiter' | 'headerRowIndex' | 'shape'>
>;

interface SourceCardProps {
  source: SourceDraft;
  readOnly?: boolean;
  canAddSheet: boolean;
  onChange: (options: SourceOptions) => void;
  onRemove: () => void;
  onAddSheet: () => void;
  onReselect: (file: File) => void;
}

/** One file (and sheet) of the import: its read options, shape and a raw preview. */
export function SourceCard({
  source,
  readOnly = false,
  canAddSheet,
  onChange,
  onRemove,
  onAddSheet,
  onReselect,
}: SourceCardProps) {
  const { t } = useTranslation();
  const id = useId();
  const title = source.sheetName ? `${source.fileName} · ${source.sheetName}` : source.fileName;
  const data = source.data;
  const headerRowIndex = data?.headerRowIndex ?? source.headerRowIndex ?? 0;

  return (
    <article className="import-source" aria-labelledby={`${id}-title`}>
      <header className="import-source__header">
        <div>
          <h3 id={`${id}-title`} className="import-source__title">
            {title}
          </h3>
          <p className="import-source__meta">
            {[
              formatFileSize(source.sizeBytes),
              t(KIND_LABELS[source.kind]),
              data && source.file && !source.reading && data.rows.length > 0
                ? t('imports.upload.rowCount', { count: data.rows.length })
                : null,
            ]
              .filter(Boolean)
              .join(' · ')}
          </p>
        </div>
        {!readOnly && (
          <button
            type="button"
            className="button"
            aria-label={t('imports.upload.removeLabel', { name: title })}
            onClick={onRemove}
          >
            {t('imports.upload.remove')}
          </button>
        )}
      </header>

      {source.file === null && !readOnly ? (
        <div className="import-source__reselect">
          <p>{t('imports.upload.reselect')}</p>
          <label className="button">
            {t('imports.upload.reselectButton')}
            <input
              type="file"
              className="visually-hidden"
              accept={FILE_ACCEPT}
              aria-label={t('imports.upload.reselectButton')}
              onChange={(event) => {
                const file = event.target.files?.[0];
                event.target.value = '';
                if (file) onReselect(file);
              }}
            />
          </label>
          {source.errorKey && (
            <p className="import-source__error" role="alert">
              {t(source.errorKey)}
            </p>
          )}
        </div>
      ) : (
        source.file !== null && (
          <>
            <div className="import-source__options">
              {source.kind !== 'csv' && (
                <label>
                  <span>{t('imports.upload.sheet')}</span>
                  <select
                    value={source.sheetName ?? ''}
                    disabled={readOnly}
                    onChange={(event) => onChange({ sheetName: event.target.value })}
                  >
                    {source.sheets.map((sheet) => (
                      <option key={sheet.name} value={sheet.name}>
                        {sheet.hidden
                          ? t('imports.upload.hiddenSheet', { name: sheet.name })
                          : sheet.name}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              {source.kind === 'csv' && (
                <>
                  <label>
                    <span>{t('imports.upload.encoding')}</span>
                    <select
                      value={source.encoding}
                      disabled={readOnly}
                      onChange={(event) =>
                        onChange({ encoding: event.target.value as CsvEncoding | 'auto' })
                      }
                    >
                      <option value="auto">
                        {t('imports.upload.automatic', {
                          detected: source.detectedEncoding
                            ? t(ENCODING_LABELS[source.detectedEncoding])
                            : '–',
                        })}
                      </option>
                      {ENCODING_CHOICES.map((encoding) => (
                        <option key={encoding} value={encoding}>
                          {t(ENCODING_LABELS[encoding])}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>
                    <span>{t('imports.upload.delimiter')}</span>
                    <select
                      value={source.delimiter}
                      disabled={readOnly}
                      onChange={(event) =>
                        onChange({ delimiter: event.target.value as Delimiter | 'auto' })
                      }
                    >
                      <option value="auto">
                        {t('imports.upload.automatic', {
                          detected: source.detectedDelimiter
                            ? t(DELIMITER_LABELS[source.detectedDelimiter])
                            : '–',
                        })}
                      </option>
                      {DELIMITER_CHOICES.map((delimiter) => (
                        <option key={delimiter} value={delimiter}>
                          {t(DELIMITER_LABELS[delimiter])}
                        </option>
                      ))}
                    </select>
                  </label>
                </>
              )}
              <label>
                <span>{t('imports.upload.headerRow')}</span>
                <input
                  type="number"
                  min={1}
                  max={1000}
                  inputMode="numeric"
                  value={headerRowIndex + 1}
                  disabled={readOnly}
                  onChange={(event) => {
                    const row = Number(event.target.value);
                    if (Number.isInteger(row) && row >= 1 && row <= 1000) {
                      onChange({ headerRowIndex: row - 1 });
                    }
                  }}
                />
              </label>
            </div>

            <fieldset className="import-source__shapes" disabled={readOnly}>
              <legend>{t('imports.upload.importAs')}</legend>
              {IMPORT_SHAPES.map((shape: ImportShape) => (
                <label key={shape} className="import-source__shape">
                  <input
                    type="radio"
                    name={`${id}-shape`}
                    value={shape}
                    checked={source.shape === shape}
                    onChange={() => onChange({ shape })}
                  />
                  <span>
                    <span className="import-source__shape-label">{t(SHAPE_LABELS[shape])}</span>
                    <span className="import-source__hint">{t(SHAPE_HINTS[shape])}</span>
                  </span>
                </label>
              ))}
            </fieldset>

            <SourceStatus source={source} />

            {data?.preview && data.preview.length > 0 && !source.reading && (
              <Preview
                name={title}
                rows={data.preview}
                headerRowIndex={headerRowIndex}
                width={Math.max(data.headers.length, ...data.preview.map((row) => row.length))}
              />
            )}

            {!readOnly && source.kind !== 'csv' && canAddSheet && (
              <button type="button" className="button button--link" onClick={onAddSheet}>
                {t('imports.upload.addSheet')}
              </button>
            )}
          </>
        )
      )}
    </article>
  );
}

function SourceStatus({ source }: { source: SourceDraft }) {
  const { t } = useTranslation();
  if (source.reading) {
    return (
      <p className="import-source__status" role="status">
        {t('imports.upload.reading')}
      </p>
    );
  }
  if (source.errorKey) {
    return (
      <p className="import-source__error" role="alert">
        {t(source.errorKey)}
      </p>
    );
  }
  const data = source.data;
  if (!data) return null;
  if (data.rows.length === 0) {
    return (
      <p className="import-source__error" role="alert">
        {t('imports.upload.noRows')}
      </p>
    );
  }
  const quote = data.warnings.find((warning) => warning.code === 'unclosed_quote');
  if (quote) {
    return (
      <p className="import-source__error" role="alert">
        {t('imports.upload.unclosedQuote', { row: quote.row })}
      </p>
    );
  }
  const ragged = data.warnings.filter((warning) => warning.code === 'ragged_row').length;
  const rowLimit = data.warnings.some((warning) => warning.code === 'row_limit_reached');
  const precision = data.warnings.some((warning) => warning.code === 'number_precision_risk');
  if (!ragged && !rowLimit && !precision) return null;
  return (
    <ul className="import-source__warnings">
      {ragged > 0 && <li>{t('imports.upload.warnings.ragged', { count: ragged })}</li>}
      {rowLimit && <li>{t('imports.upload.warnings.rowLimit')}</li>}
      {precision && <li>{t('imports.upload.warnings.precision')}</li>}
    </ul>
  );
}

interface PreviewProps {
  name: string;
  rows: string[][];
  headerRowIndex: number;
  width: number;
}

/** The sheet's first rows as they are in the file, the header row marked. */
function Preview({ name, rows, headerRowIndex, width }: PreviewProps) {
  const { t } = useTranslation();
  const shown = rows.slice(0, Math.max(PREVIEW_ROWS, headerRowIndex + 4));
  const columns = Array.from({ length: width }, (_, index) => index);
  return (
    <div
      className="import-preview"
      tabIndex={0}
      role="region"
      aria-label={t('imports.upload.preview', { name })}
    >
      <table>
        <caption className="visually-hidden">{t('imports.upload.preview', { name })}</caption>
        <tbody>
          {shown.map((row, index) => {
            const isHeader = index === headerRowIndex;
            return (
              <tr
                // Rows have no id; their position is what they are.
                key={index}
                className={isHeader ? 'import-preview__header' : undefined}
                aria-current={isHeader ? 'true' : undefined}
              >
                <th scope="row" className="import-preview__number">
                  {isHeader ? (
                    <>
                      {index + 1}
                      <span className="visually-hidden"> {t('imports.upload.headerMarker')}</span>
                    </>
                  ) : (
                    index + 1
                  )}
                </th>
                {columns.map((column) => (
                  <td key={column}>{row[column] ?? ''}</td>
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
