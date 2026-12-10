import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { StagedRowIssue } from '@/api/imports';

import { issueMessage, type RowPlace, worstSeverity } from './issueLabels';

interface IssueCellProps {
  text: string;
  issues: readonly StagedRowIssue[];
  /** "E-post", for the edit field's label. */
  columnLabel: string;
  rowNumber: number;
  /** The row's file and sheet, for "Annat värde än på rad 12" (#59). */
  here?: RowPlace;
  editable: boolean;
  /** Sends the new text; the server normalizes and validates it again (#54). */
  onSave: (text: string) => Promise<unknown>;
}

/**
 * One cell of "Granska" (#58): red with an error, amber with a warning, the problem as
 * its tooltip (and for screen readers). Click to edit; Enter or leaving the field saves,
 * Escape cancels.
 */
export function IssueCell({
  text,
  issues,
  columnLabel,
  rowNumber,
  here,
  editable,
  onSave,
}: IssueCellProps) {
  const { t } = useTranslation();
  const [draft, setDraft] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  // Enter saves and disables the field, whose blur must not save a second time.
  const inFlight = useRef(false);
  const editing = draft !== null;
  useEffect(() => {
    // Opened by the user's own click: the field they are about to type in.
    if (!editing) return;
    input.current?.focus();
    input.current?.select();
  }, [editing]);
  const severity = worstSeverity(issues);
  const messages = issues.map((issue) => issueMessage(issue, t, here)).join(' ');
  const className = ['import-review__cell', severity && `import-review__cell--${severity}`]
    .filter(Boolean)
    .join(' ');

  async function save(value: string) {
    if (inFlight.current) return;
    if (value === text) {
      setDraft(null);
      return;
    }
    inFlight.current = true;
    setSaving(true);
    try {
      await onSave(value);
      setDraft(null);
    } catch {
      // The step shows the error; the field stays open with what was typed.
    } finally {
      inFlight.current = false;
      setSaving(false);
    }
  }

  let content;
  if (draft !== null) {
    content = (
      <input
        className="import-review__input"
        aria-label={t('imports.review.editCell', { column: columnLabel, row: rowNumber })}
        ref={input}
        value={draft}
        disabled={saving}
        onChange={(event) => setDraft(event.target.value)}
        onBlur={() => void save(draft)}
        onKeyDown={(event) => {
          if (event.key === 'Enter') {
            event.preventDefault();
            void save(draft);
          } else if (event.key === 'Escape') {
            event.preventDefault();
            setDraft(null);
          }
        }}
      />
    );
  } else if (editable) {
    content = (
      <button
        type="button"
        className="import-review__cell-button"
        aria-label={t('imports.review.editCellValue', {
          column: columnLabel,
          row: rowNumber,
          value: text || t('imports.review.emptyValue'),
        })}
        onClick={() => setDraft(text)}
      >
        {text}
      </button>
    );
  } else {
    content = <span className="import-review__cell-text">{text}</span>;
  }

  return (
    <td className={className} title={messages || undefined}>
      {content}
      {messages && <span className="visually-hidden"> {messages}</span>}
    </td>
  );
}
